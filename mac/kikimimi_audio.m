// ききみみの、Mac で音を取る小さなアプリ。マイク（自分）か、Mac から出る音まるごと（相手）を取り、
// 速記係（recorder/audio_mac.py）へ、この Mac の中だけのつなぎ口（Unix ソケット）で渡す。
//
//   kikimimi-audio --kind mic|loopback --socket <つなぐ所> [--device <装置の名前の一部>]
//
// なぜ速記係の中で取らずに、別のアプリにするか:
//   macOS の録音の許可は「アプリ」に付く。速記係は Claude のアプリやターミナルから起動されるので、そのまま取ると、
//   Claude やターミナルが動かす物ぜんぶに録音を許すことになる。このアプリだけに付くようにするため、open で起動する。
//
// 相手の音は Core Audio のタップ（macOS 14.2 から）で取る。許可は「システムオーディオの録音」だけで、画面の収録の許可は要らない。
//   https://developer.apple.com/documentation/coreaudio/capturing-system-audio-with-core-audio-taps
// タップの口は macOS 14.2 より前の SDK（Xcode 15.1 より前）に載っていないので、動かすときに名前で探す。古い道具でも作れる。
//
// 渡す物: 1 件ごとに、種類 1 バイト（J か A）+ 長さ 4 バイト（リトルエンディアン）+ 中身
//   J  JSON。最初に {"device","rate","state"}（state は ok か、許可の窓を出している間の waiting。変わったら {"state"} をまた送る）。だめなら {"error"}
//   A  float32・モノラルの音（0.1 秒ずつ。rate は最初の J の値）
// 速記係がつなぎ口を閉じたら終わる。装置が抜かれた・サンプルレートが変わったときも {"error"} を送って終わり、速記係が起動し直す。

#import <AVFoundation/AVFoundation.h>
#import <AppKit/AppKit.h>
#import <CoreAudio/CoreAudio.h>
#include <dlfcn.h>
#include <sys/socket.h>
#include <sys/un.h>

@interface NSObject (KikimimiTapDescription)  // CATapDescription の、ここで使う分だけ
- (instancetype)initStereoGlobalTapButExcludeProcesses:(NSArray<NSNumber *> *)processes;
- (instancetype)initExcludingProcesses:(NSArray<NSNumber *> *)processes andDeviceUID:(NSString *)uid withStream:(NSInteger)stream;
- (void)setPrivate:(BOOL)value;
- (NSUUID *)UUID;
@end

typedef OSStatus (*CreateTap)(id description, AudioObjectID *outTap);
typedef OSStatus (*DestroyTap)(AudioObjectID tap);

static int gSocket = -1;
static dispatch_queue_t gWriter;  // 送るのも、終わるのも、この列で順に行う
static AudioObjectID gDevice = kAudioObjectUnknown;  // 音を読む装置（相手の音なら、タップを入れた仮の装置）
static AudioObjectID gTap = kAudioObjectUnknown;
static AudioDeviceIOProcID gProc = NULL;
static BOOL gAggregate = NO;

// --- 送る ---
static BOOL sendAll(const void *data, size_t n) {
    const char *p = data;
    while (n > 0) {
        ssize_t k = write(gSocket, p, n);
        if (k < 0 && errno == EINTR) continue;
        if (k <= 0) return NO;
        p += k;
        n -= (size_t)k;
    }
    return YES;
}

static void cleanupAndExit(int code) {
    // 許可の窓が出たままだと、装置を止める呼び出しが返ってこないことがある。待たずに終わる（仮の装置とタップは macOS が片付ける）
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC), dispatch_get_global_queue(QOS_CLASS_DEFAULT, 0), ^{ _exit(code); });
    if (gProc) {
        AudioDeviceStop(gDevice, gProc);
        AudioDeviceDestroyIOProcID(gDevice, gProc);
    }
    if (gAggregate) AudioHardwareDestroyAggregateDevice(gDevice);
    if (gTap != kAudioObjectUnknown) {
        DestroyTap destroy = (DestroyTap)dlsym(RTLD_DEFAULT, "AudioHardwareDestroyProcessTap");
        if (destroy) destroy(gTap);
    }
    if (gSocket >= 0) close(gSocket);
    _exit(code);
}

static void sendMessage(char kind, NSData *body) {  // gWriter の上で呼ぶ
    uint8_t head[5] = {(uint8_t)kind};
    uint32_t n = CFSwapInt32HostToLittle((uint32_t)body.length);
    memcpy(head + 1, &n, 4);
    if (!sendAll(head, 5) || !sendAll(body.bytes, body.length)) cleanupAndExit(0);  // 速記係が閉じた
}

static void sendJSON(NSDictionary *obj) {
    NSData *body = [NSJSONSerialization dataWithJSONObject:obj options:0 error:nil];
    dispatch_async(gWriter, ^{ sendMessage('J', body); });
}

static void fail(NSString *why) {
    sendJSON(@{@"error" : why});
    dispatch_async(gWriter, ^{ cleanupAndExit(1); });
}

static NSString *code(OSStatus st) {  // Core Audio の失敗の番号。4 文字の符号のことが多い
    char c[5] = {(char)(st >> 24), (char)(st >> 16), (char)(st >> 8), (char)st, 0};
    for (int i = 0; i < 4; i++) {
        if (c[i] < 32 || c[i] > 126) return [NSString stringWithFormat:@"%d", (int)st];
    }
    return [NSString stringWithFormat:@"%d '%s'", (int)st, c];
}

// --- 装置 ---
static AudioObjectPropertyAddress addr(AudioObjectPropertySelector sel, AudioObjectPropertyScope scope) {
    return (AudioObjectPropertyAddress){sel, scope, kAudioObjectPropertyElementMain};
}

static NSString *stringOf(AudioObjectID obj, AudioObjectPropertySelector sel) {
    AudioObjectPropertyAddress a = addr(sel, kAudioObjectPropertyScopeGlobal);
    CFStringRef s = NULL;
    UInt32 size = sizeof(s);
    if (AudioObjectGetPropertyData(obj, &a, 0, NULL, &size, &s) != noErr || !s) return @"";
    return CFBridgingRelease(s);
}

static AudioObjectID defaultDevice(AudioObjectPropertySelector sel) {
    AudioObjectPropertyAddress a = addr(sel, kAudioObjectPropertyScopeGlobal);
    AudioObjectID dev = kAudioObjectUnknown;
    UInt32 size = sizeof(dev);
    AudioObjectGetPropertyData(kAudioObjectSystemObject, &a, 0, NULL, &size, &dev);
    return dev;
}

static AudioObjectID deviceNamed(NSString *part, AudioObjectPropertyScope scope) {  // 名前に part が入っていて、その向きの音の口がある装置
    AudioObjectPropertyAddress a = addr(kAudioHardwarePropertyDevices, kAudioObjectPropertyScopeGlobal);
    UInt32 size = 0;
    if (AudioObjectGetPropertyDataSize(kAudioObjectSystemObject, &a, 0, NULL, &size) != noErr) return kAudioObjectUnknown;
    NSMutableData *ids = [NSMutableData dataWithLength:size];
    if (AudioObjectGetPropertyData(kAudioObjectSystemObject, &a, 0, NULL, &size, ids.mutableBytes) != noErr) return kAudioObjectUnknown;
    const AudioObjectID *list = ids.bytes;
    for (UInt32 i = 0; i < size / sizeof(AudioObjectID); i++) {
        AudioObjectPropertyAddress streams = addr(kAudioDevicePropertyStreams, scope);
        UInt32 n = 0;
        AudioObjectGetPropertyDataSize(list[i], &streams, 0, NULL, &n);
        if (n > 0 && [stringOf(list[i], kAudioObjectPropertyName) containsString:part]) return list[i];
    }
    return kAudioObjectUnknown;
}

static double sampleRate(AudioObjectID dev) {
    AudioObjectPropertyAddress a = addr(kAudioDevicePropertyNominalSampleRate, kAudioObjectPropertyScopeGlobal);
    Float64 rate = 0;
    UInt32 size = sizeof(rate);
    return AudioObjectGetPropertyData(dev, &a, 0, NULL, &size, &rate) == noErr ? rate : 0;
}

// Mac から出る音まるごとを取るタップを作り、それだけを入れた仮の装置（ほかのアプリからは見えない）にする
static AudioObjectID makeTapDevice(NSString *outputUID, NSString **why) {
    Class cls = NSClassFromString(@"CATapDescription");
    CreateTap create = (CreateTap)dlsym(RTLD_DEFAULT, "AudioHardwareCreateProcessTap");
    if (!cls || !create || ![cls instancesRespondToSelector:@selector(initStereoGlobalTapButExcludeProcesses:)]) {
        *why = @"Mac から出る音を取るには、macOS 14.2 以降が要る";
        return kAudioObjectUnknown;
    }
    id desc = outputUID ? [[cls alloc] initExcludingProcesses:@[] andDeviceUID:outputUID withStream:0]
                        : [[cls alloc] initStereoGlobalTapButExcludeProcesses:@[]];
    [desc setPrivate:YES];
    OSStatus st = create(desc, &gTap);
    if (st != noErr) {
        *why = [NSString stringWithFormat:@"Mac から出る音の取り口を作れなかった（%@）", code(st)];
        return kAudioObjectUnknown;
    }
    NSDictionary *spec = @{
        @kAudioAggregateDeviceNameKey : @"ききみみ（相手の音）",
        @kAudioAggregateDeviceUIDKey : [@"local.kikimimi." stringByAppendingString:NSUUID.UUID.UUIDString],
        @kAudioAggregateDeviceIsPrivateKey : @YES,
        @"taps" : @[ @{@"uid" : [desc UUID].UUIDString, @"drift" : @YES} ],  // kAudioAggregateDeviceTapListKey・kAudioSubTapUIDKey
    };
    AudioObjectID dev = kAudioObjectUnknown;
    st = AudioHardwareCreateAggregateDevice((__bridge CFDictionaryRef)spec, &dev);
    if (st != noErr) {
        *why = [NSString stringWithFormat:@"Mac から出る音を読む仮の装置を作れなかった（%@）", code(st)];
        return kAudioObjectUnknown;
    }
    gAggregate = YES;
    return dev;
}

// --- 取り始める ---
static void watchDevice(double rate) {  // 抜かれた・レートが変わったら終わる（速記係が開き直す）
    AudioObjectPropertyAddress alive = addr(kAudioDevicePropertyDeviceIsAlive, kAudioObjectPropertyScopeGlobal);
    AudioObjectAddPropertyListenerBlock(gDevice, &alive, dispatch_get_main_queue(), ^(UInt32 n, const AudioObjectPropertyAddress *a) {
        fail(@"音の装置が外れた");
    });
    AudioObjectPropertyAddress r = addr(kAudioDevicePropertyNominalSampleRate, kAudioObjectPropertyScopeGlobal);
    AudioObjectAddPropertyListenerBlock(gDevice, &r, dispatch_get_main_queue(), ^(UInt32 n, const AudioObjectPropertyAddress *a) {
        if (sampleRate(gDevice) != rate) fail(@"音の装置のサンプルレートが変わった");
    });
}

static void startReading(double rate) {
    NSUInteger chunk = (NSUInteger)(rate / 10) * sizeof(float);
    NSMutableData *pending = [NSMutableData dataWithCapacity:chunk * 2];
    AudioDeviceIOBlock onAudio =
        ^(const AudioTimeStamp *now, const AudioBufferList *in, const AudioTimeStamp *inTime, AudioBufferList *out, const AudioTimeStamp *outTime) {
            UInt32 channels = 0, frames = 0;
            for (UInt32 b = 0; b < in->mNumberBuffers; b++) {
                const AudioBuffer *buf = &in->mBuffers[b];
                if (!buf->mData || !buf->mNumberChannels) continue;
                UInt32 f = buf->mDataByteSize / (UInt32)sizeof(float) / buf->mNumberChannels;
                frames = channels ? MIN(frames, f) : f;
                channels += buf->mNumberChannels;
            }
            if (!frames) return;
            NSMutableData *mono = [NSMutableData dataWithLength:frames * sizeof(float)];
            float *dst = mono.mutableBytes;
            for (UInt32 b = 0; b < in->mNumberBuffers; b++) {
                const AudioBuffer *buf = &in->mBuffers[b];
                if (!buf->mData || !buf->mNumberChannels) continue;
                const float *src = buf->mData;
                for (UInt32 i = 0; i < frames; i++) {
                    for (UInt32 c = 0; c < buf->mNumberChannels; c++) dst[i] += src[i * buf->mNumberChannels + c] / channels;
                }
            }
            dispatch_async(gWriter, ^{
                [pending appendData:mono];
                if (pending.length >= chunk) {
                    sendMessage('A', pending);
                    pending.length = 0;
                }
            });
        };
    // 相手の音は、初めての 1 回、許可の窓に答えるまで、ここの Core Audio の呼び出しが返ってこない
    // （macOS 14.6 では受け口を作る所で止まり、90 秒ほどで失敗になる）。その間も速記係の合図を受けられるように、別の列で呼ぶ
    __block BOOL returned = NO;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        if (!returned) sendJSON(@{@"state" : @"waiting"});
    });
    dispatch_async(dispatch_queue_create("kikimimi.start", DISPATCH_QUEUE_SERIAL), ^{
        AudioDeviceIOProcID proc = NULL;
        OSStatus st = AudioDeviceCreateIOProcIDWithBlock(&proc, gDevice, dispatch_queue_create("kikimimi.io", DISPATCH_QUEUE_SERIAL), onAudio);
        if (st == noErr) st = AudioDeviceStart(gDevice, proc);
        dispatch_async(dispatch_get_main_queue(), ^{
            returned = YES;
            gProc = proc;
            if (st != noErr) return fail([NSString stringWithFormat:@"音の装置を動かせなかった（%@）。録音の許可の窓が出ていないかを見る", code(st)]);
            sendJSON(@{@"state" : @"ok"});
            watchDevice(rate);
        });
    });
}

static void start(NSString *kind, NSString *want) {
    BOOL mic = [kind isEqualToString:@"mic"];
    AudioObjectPropertyScope scope = mic ? kAudioObjectPropertyScopeInput : kAudioObjectPropertyScopeOutput;
    AudioObjectID dev = want.length ? deviceNamed(want, scope) : kAudioObjectUnknown;
    BOOL chosen = dev != kAudioObjectUnknown;
    if (want.length && !chosen && !mic) return fail([NSString stringWithFormat:@"出力の装置が見つからない: %@", want]);
    if (!chosen) dev = defaultDevice(mic ? kAudioHardwarePropertyDefaultInputDevice : kAudioHardwarePropertyDefaultOutputDevice);
    if (dev == kAudioObjectUnknown) return fail(mic ? @"マイクが見つからない" : @"音の出力先が見つからない");
    NSString *name = stringOf(dev, kAudioObjectPropertyName);

    if (!mic) {
        NSString *why = nil;
        gDevice = makeTapDevice(chosen ? stringOf(dev, kAudioDevicePropertyDeviceUID) : nil, &why);
        if (gDevice == kAudioObjectUnknown) return fail(why);
        double rate = sampleRate(gDevice);
        if (rate <= 0) return fail(@"Mac から出る音のサンプルレートが読めない");
        sendJSON(@{@"device" : name, @"rate" : @(rate), @"state" : @"ok"});
        return startReading(rate);  // 初めての 1 回は、ここで macOS が「システムオーディオの録音」の許可の画面を出す
    }

    gDevice = dev;
    double rate = sampleRate(dev);
    if (rate <= 0) return fail(@"マイクのサンプルレートが読めない");
    NSString *denied = @"マイクの許可が無い。システム設定の「プライバシーとセキュリティ」→「マイク」で「ききみみ」をオンにする";
    AVAuthorizationStatus st = [AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio];
    if (st == AVAuthorizationStatusDenied || st == AVAuthorizationStatusRestricted) return fail(denied);
    sendJSON(@{@"device" : name, @"rate" : @(rate), @"state" : st == AVAuthorizationStatusAuthorized ? @"ok" : @"waiting"});
    if (st == AVAuthorizationStatusAuthorized) return startReading(rate);
    [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio completionHandler:^(BOOL granted) {
        dispatch_async(dispatch_get_main_queue(), ^{
            if (granted) startReading(rate);
            else fail(denied);
        });
    }];
}

static NSString *option(NSArray<NSString *> *args, NSString *key) {
    NSUInteger i = [args indexOfObject:key];
    return i != NSNotFound && i + 1 < args.count ? args[i + 1] : @"";
}

int main(void) {
    @autoreleasepool {
        signal(SIGPIPE, SIG_IGN);
        NSArray<NSString *> *args = NSProcessInfo.processInfo.arguments;
        NSString *kind = option(args, @"--kind"), *path = option(args, @"--socket"), *device = option(args, @"--device");
        struct sockaddr_un to = {.sun_family = AF_UNIX};
        if (![@[ @"mic", @"loopback" ] containsObject:kind] || !path.length || strlen(path.fileSystemRepresentation) >= sizeof(to.sun_path)) {
            fprintf(stderr, "使い方: kikimimi-audio --kind mic|loopback --socket <つなぐ所> [--device <装置の名前の一部>]\n");
            return 2;
        }
        strlcpy(to.sun_path, path.fileSystemRepresentation, sizeof(to.sun_path));
        gSocket = socket(AF_UNIX, SOCK_STREAM, 0);
        if (gSocket < 0 || connect(gSocket, (struct sockaddr *)&to, sizeof(to)) != 0) return 1;  // 速記係がもう待っていない
        gWriter = dispatch_queue_create("kikimimi.writer", DISPATCH_QUEUE_SERIAL);

        // 速記係は何も送ってこない。読めるようになったら、閉じられたということ
        dispatch_source_t closed = dispatch_source_create(DISPATCH_SOURCE_TYPE_READ, (uintptr_t)gSocket, 0, dispatch_get_main_queue());
        dispatch_source_set_event_handler(closed, ^{
            char c;
            if (read(gSocket, &c, 1) <= 0) cleanupAndExit(0);
        });
        dispatch_resume(closed);

        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        dispatch_async(dispatch_get_main_queue(), ^{ start(kind, device); });
        [NSApp run];
    }
    return 0;
}
