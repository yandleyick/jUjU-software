#import "Player.h"
#import "Palette.h"
#import "Transport.h"
#import <QuartzCore/QuartzCore.h>
#import <math.h>

// Signatures from VideoLAN's VLCKit 3.7.3 public headers. The framework loads from
// this app's private Frameworks directory so a broken install can show an error.
@protocol MNClock <NSObject>
+ (instancetype)timeWithNumber:(NSNumber *)number;
@property (readonly) NSNumber *value;
@end
@protocol MNMovie <NSObject>
+ (instancetype)mediaWithURL:(NSURL *)url;
- (void)addOption:(NSString *)option;
@property (readonly) id<MNClock> length;
@end
@protocol MNSound <NSObject>
@property int volume;
@end
@protocol MNDeck <NSObject>
@property (strong) id drawable;
@property (strong) id<MNMovie> media;
@property (strong) id<MNClock> time;
@property (readonly) id<MNSound> audio;
@property (readonly) NSInteger state;
@property (readonly, getter=isPlaying) BOOL playing;
@property (readonly, getter=isSeekable) BOOL seekable;
@property (readonly) BOOL canPause;
@property int currentAudioTrackIndex;
@property int currentVideoSubTitleIndex;
@property (readonly) NSArray<NSString *> *audioTrackNames, *videoSubTitlesNames;
@property (readonly) NSArray<NSNumber *> *audioTrackIndexes, *videoSubTitlesIndexes;
- (void)play;
- (void)pause;
- (void)stop;
@end

@interface MNPlayerSurface : NSView
@property (nonatomic, copy) BOOL (^command)(NSEvent *);
@end
@implementation MNPlayerSurface
- (BOOL)acceptsFirstResponder { return YES; }
- (void)keyDown:(NSEvent *)event {
    if (!(self.command && self.command(event))) [super keyDown:event];
}
@end

static NSTextField *MNLabel(CGFloat size, NSColor *color) {
    NSTextField *f = [NSTextField labelWithString:@""];
    f.font = [NSFont systemFontOfSize:size weight:NSFontWeightMedium];
    f.textColor = color;
    f.lineBreakMode = NSLineBreakByTruncatingMiddle;
    return f;
}

static NSButton *MNButton(NSString *title, NSString *label, id target, SEL action) {
    NSButton *b = [NSButton buttonWithTitle:title target:target action:action];
    b.bezelStyle = NSBezelStyleRounded;
    b.toolTip = label;
    [b setAccessibilityLabel:label];
    return b;
}

static NSString *MNTime(double seconds) {
    long v = (long)MAX(0, seconds);
    return v >= 3600 ? [NSString stringWithFormat:@"%ld:%02ld:%02ld", v / 3600, v / 60 % 60, v % 60]
                     : [NSString stringWithFormat:@"%ld:%02ld", v / 60, v % 60];
}

// libvlc stop is asynchronous. Retain the old player and its separate drawable
// through the stopped event when closing or replacing a movie.
static void MNRetire(id<MNDeck> old) {
    if (!old) return;
    [old stop];
    __block NSUInteger stoppedTicks = 0, ticks = 0;
    [NSTimer scheduledTimerWithTimeInterval:0.15 repeats:YES block:^(NSTimer *timer) {
        if (old.state == MNStopped) stoppedTicks++; else stoppedTicks = 0;
        if (stoppedTicks >= 2 || ++ticks > 80) {
            old.drawable = nil;
            [timer invalidate];
        }
    }];
}

@implementation MNPlayer {
    MNPlayerSurface *_surface;
    NSView *_stage, *_canvas;
    NSTextField *_title, *_message, *_clock;
    NSButton *_play, *_friends, *_room;
    NSSlider *_seek, *_volume;
    NSPopUpButton *_audio, *_subs;
    id<MNDeck> _deck;
    NSTimer *_timer;
    id _stateObserver, _timeObserver;
    NSInteger _terminalState;
    double _observedTime, _emittedAt;
    NSArray *_audioSignature, *_subtitleSignature;
    NSString *_path, *_language, *_displayName;
    MNTransport _transport;
    BOOL _guest;
}

- (instancetype)initWithFrame:(NSRect)bounds {
    if (!(self = [super init])) return nil;
    _transport = MNNewTransport(false);
    _surface = [[MNPlayerSurface alloc] initWithFrame:bounds];
    _surface.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    _surface.wantsLayer = YES;
    _surface.layer.backgroundColor = MNCreamColor().CGColor;
    _stage = [[NSView alloc] init];
    _stage.wantsLayer = YES;
    _stage.layer.backgroundColor = NSColor.blackColor.CGColor;
    _stage.translatesAutoresizingMaskIntoConstraints = NO;
    [_surface addSubview:_stage];
    _message = MNLabel(15, MNCreamColor());
    _message.translatesAutoresizingMaskIntoConstraints = NO;
    _message.alignment = NSTextAlignmentCenter;
    _message.maximumNumberOfLines = 2;
    [_surface addSubview:_message];

    NSButton *back = MNButton(@"‹  Back", @"Return to library", self, @selector(close:));
    NSButton *full = MNButton(@"Full screen", @"Toggle full screen", self, @selector(fullscreen:));
    _friends = MNButton(@"Friends", @"Friends and invitations (⌘K)", self, @selector(friends:));
    _room = MNButton(@"Watch together", @"Watch together (⌘R)", self, @selector(room:));
    _room.contentTintColor = [NSColor colorWithSRGBRed:.17 green:.39 blue:.39 alpha:1];
    _room.cell.lineBreakMode = NSLineBreakByTruncatingTail;
    [_room.widthAnchor constraintLessThanOrEqualToConstant:164].active = YES;
    NSButton *youtube = MNButton(@"YouTube", @"Import a YouTube video (⌘U)", self, @selector(youtube:));
    _title = MNLabel(13, NSColor.labelColor);
    [_title setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    [_title setContentCompressionResistancePriority:200 forOrientation:NSLayoutConstraintOrientationHorizontal];
    _play = MNButton(@"Play", @"Play or pause", self, @selector(toggle:));
    _seek = [NSSlider sliderWithValue:0 minValue:0 maxValue:1 target:self action:@selector(scrub:)];
    _seek.continuous = NO;
    [_seek setAccessibilityLabel:@"Movie position"];
    _volume = [NSSlider sliderWithValue:85 minValue:0 maxValue:100 target:self action:@selector(volume:)];
    [_volume setAccessibilityLabel:@"Volume"];
    _volume.toolTip = @"Volume";
    [_volume.widthAnchor constraintEqualToConstant:66].active = YES;
    _clock = MNLabel(12, NSColor.secondaryLabelColor);
    _clock.font = [NSFont monospacedDigitSystemFontOfSize:12 weight:NSFontWeightRegular];
    _audio = [self popup:@"Audio" action:@selector(audio:)];
    _subs = [self popup:@"Subtitles" action:@selector(subtitles:)];
    NSStackView *top = [NSStackView stackViewWithViews:@[back, _title, _room, _friends, youtube, full]];
    NSStackView *buttons = [NSStackView stackViewWithViews:@[_play, _clock, [NSView new], _audio, _subs, _volume]];
    for (NSStackView *row in @[top, buttons]) {
        row.orientation = NSUserInterfaceLayoutOrientationHorizontal;
        row.alignment = NSLayoutAttributeCenterY;
        row.spacing = 10;
        row.translatesAutoresizingMaskIntoConstraints = NO;
        [_surface addSubview:row];
    }
    _seek.translatesAutoresizingMaskIntoConstraints = NO;
    [_surface addSubview:_seek];
    [NSLayoutConstraint activateConstraints:@[
        [top.leadingAnchor constraintEqualToAnchor:_surface.leadingAnchor constant:18],
        [top.trailingAnchor constraintEqualToAnchor:_surface.trailingAnchor constant:-18],
        [top.topAnchor constraintEqualToAnchor:_surface.topAnchor constant:10],
        [_stage.topAnchor constraintEqualToAnchor:top.bottomAnchor constant:8],
        [_stage.leadingAnchor constraintEqualToAnchor:_surface.leadingAnchor],
        [_stage.trailingAnchor constraintEqualToAnchor:_surface.trailingAnchor],
        [_stage.bottomAnchor constraintEqualToAnchor:_seek.topAnchor constant:-7],
        [_message.centerXAnchor constraintEqualToAnchor:_stage.centerXAnchor],
        [_message.centerYAnchor constraintEqualToAnchor:_stage.centerYAnchor],
        [_message.widthAnchor constraintLessThanOrEqualToAnchor:_stage.widthAnchor constant:-28],
        [_seek.leadingAnchor constraintEqualToAnchor:top.leadingAnchor],
        [_seek.trailingAnchor constraintEqualToAnchor:top.trailingAnchor],
        [_seek.bottomAnchor constraintEqualToAnchor:buttons.topAnchor constant:-5],
        [buttons.leadingAnchor constraintEqualToAnchor:top.leadingAnchor],
        [buttons.trailingAnchor constraintEqualToAnchor:top.trailingAnchor],
        [buttons.bottomAnchor constraintEqualToAnchor:_surface.bottomAnchor constant:-11]
    ]];
    __weak MNPlayer *weak = self;
    _surface.command = ^BOOL(NSEvent *e) {
        MNPlayer *p = weak;
        if (!p || (e.modifierFlags & (NSEventModifierFlagCommand | NSEventModifierFlagControl | NSEventModifierFlagOption))) return NO;
        switch (e.keyCode) {
            case 49: if (!e.isARepeat) [p toggle:nil]; return YES;
            case 123: if (!p->_guest) [p seekSeconds:p.positionSeconds - 5]; return YES;
            case 124: if (!p->_guest) [p seekSeconds:p.positionSeconds + 5]; return YES;
            case 3: [p fullscreen:nil]; return YES;
            case 53:
                if (p.view.window.styleMask & NSWindowStyleMaskFullScreen) [p fullscreen:nil];
                else [p close:nil];
                return YES;
            default: return NO;
        }
    };
    return self;
}

- (NSPopUpButton *)popup:(NSString *)name action:(SEL)action {
    NSPopUpButton *p = [[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO];
    p.target = self;
    p.action = action;
    p.toolTip = name;
    [p setAccessibilityLabel:name];
    [p addItemWithTitle:name];
    [p setContentCompressionResistancePriority:350 forOrientation:NSLayoutConstraintOrientationHorizontal];
    p.cell.lineBreakMode = NSLineBreakByTruncatingTail;
    [p.widthAnchor constraintLessThanOrEqualToConstant:170].active = YES;
    return p;
}

- (NSView *)view { return _surface; }
- (double)positionSeconds { return MNPositionAt(&_transport, _observedTime, _emittedAt, CACurrentMediaTime()); }
- (double)durationSeconds { return _transport.duration; }
- (BOOL)paused { return _transport.paused; }
- (BOOL)ready { return _deck && _transport.ready; }
- (void)playPath:(NSString *)path title:(NSString *)title originalLanguage:(NSString *)language paused:(BOOL)paused {
    [self stop];
    _path = [path copy]; _language = [language copy];
    _displayName = [title copy];
    _transport = MNNewTransport(paused);
    _terminalState = -1;
    _observedTime = _emittedAt = -1;
    // Keep sending an unavailable sample and receiving room status even when
    // a file has disappeared or this installation cannot load its decoder.
    __weak MNPlayer *weak = self;
    _timer = [NSTimer timerWithTimeInterval:0.25 repeats:YES block:^(NSTimer *t) {
        MNPlayer *player = weak;
        [player refresh];
        if (player.onSample) player.onSample();
    }];
    [NSRunLoop.mainRunLoop addTimer:_timer forMode:NSRunLoopCommonModes];
    _seek.doubleValue = 0;
    _seek.enabled = _play.enabled = NO;
    _clock.stringValue = @"0:00";
    _title.stringValue = title.length ? title : path.lastPathComponent.stringByDeletingPathExtension ?: @"";
    _title.toolTip = _title.stringValue;
    _audioSignature = _subtitleSignature = nil;
    [self updateMenu:_audio label:@"Audio" names:@[] ids:@[] selected:-1];
    [self updateMenu:_subs label:@"Subtitles" names:@[] ids:@[] selected:-1];
    NSDictionary *demuxers = @{@"mkv":@"mkv", @"webm":@"mkv", @"mp4":@"mp4", @"mov":@"mp4",
        @"m4v":@"mp4", @"avi":@"avi", @"ts":@"ts", @"m2ts":@"ts"};
    NSString *demux = demuxers[path.pathExtension.lowercaseString];
    NSURL *url = [NSURL fileURLWithPath:path ?: @""];
    NSNumber *regular = nil;
    [url getResourceValue:&regular forKey:NSURLIsRegularFileKey error:nil];
    if (!path.isAbsolutePath || !regular.boolValue || !demux || ![NSFileManager.defaultManager isReadableFileAtPath:path]) {
        _message.stringValue = @"This movie file is unavailable or has an unsupported format.";
        return;
    }
    NSURL *framework = [NSBundle.mainBundle.privateFrameworksURL URLByAppendingPathComponent:@"VLCKit.framework"];
    NSBundle *bundle = [NSBundle bundleWithURL:framework];
    if (!bundle || ![bundle loadAndReturnError:nil]) {
        _message.stringValue = @"The bundled video player could not load. Reinstall movie night to restore it.";
        return;
    }
    Class mediaClass = NSClassFromString(@"VLCMedia");
    Class playerClass = NSClassFromString(@"VLCMediaPlayer");
    Class viewClass = NSClassFromString(@"VLCVideoView");
    if (!mediaClass || !playerClass || !viewClass) {
        _message.stringValue = @"The bundled video player is incomplete.";
        return;
    }
    _canvas = [[viewClass alloc] initWithFrame:_stage.bounds];
    _canvas.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    [_stage addSubview:_canvas];
    _deck = [playerClass new];
    id<MNMovie> movie = [(Class<MNMovie>)mediaClass mediaWithURL:url];
    [movie addOption:[@":demux=" stringByAppendingString:demux]];
    [movie addOption:@":no-video-title-show"];
    [movie addOption:@":sub-language=eng,en,English"];
    if (paused) [movie addOption:@":start-paused"];
    if (language.length) [movie addOption:[@":audio-language=" stringByAppendingString:language]];
    if (!_deck || !movie) {
        _message.stringValue = @"The video engine could not open this movie.";
        return;
    }
    _deck.drawable = _canvas;
    _deck.media = movie;
    _deck.audio.volume = _volume.intValue;
    _message.stringValue = @"Opening movie…";
    // A Stopped event may immediately follow Ended or Error between samples.
    _stateObserver = [NSNotificationCenter.defaultCenter addObserverForName:@"VLCMediaPlayerStateChanged"
        object:_deck queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *note) {
            MNPlayer *player = weak;
            if (!player || note.object != player->_deck) return;
            NSInteger event = player->_deck.state;
            if (event == MNEnded || event == MNError) player->_terminalState = event;
        }];
    _timeObserver = [NSNotificationCenter.defaultCenter addObserverForName:@"VLCMediaPlayerTimeChanged"
        object:_deck queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *note) {
            MNPlayer *player = weak;
            if (!player || note.object != player->_deck) return;
            double clock = player->_deck.time.value.doubleValue / 1000.;
            if (clock == player->_observedTime) return;
            player->_observedTime = clock;
            player->_emittedAt = CACurrentMediaTime();
        }];
    [_deck play];
    [_surface.window makeFirstResponder:_surface];
}

- (void)seekSeconds:(double)seconds {
    if (_guest) return;
    [self applySeek:@(seconds) pause:nil];
}
- (void)applyBadge:(NSDictionary *)badge {
    _guest = [badge[@"guest"] boolValue];
    NSInteger count = [badge[@"count"] integerValue];
    _friends.title = count > 0 ? [NSString stringWithFormat:@"Friends · %ld", (long)MIN(99, count)] : @"Friends";
    [_friends setAccessibilityLabel:count > 0 ? [NSString stringWithFormat:@"Friends, %ld pending", (long)count] : @"Friends"];
    _room.title = [badge[@"inRoom"] boolValue] && [badge[@"status"] length] ? badge[@"status"] : @"Watch together";
    _room.toolTip = [NSString stringWithFormat:@"%@ · Open room (⌘R)", _room.title];
    [_room setAccessibilityLabel:_room.toolTip];
    _play.toolTip = _seek.toolTip = _guest ? @"The host controls playback" : nil;
    if (_guest) _seek.enabled = _play.enabled = NO;
}
- (void)applySeek:(NSNumber *)seconds pause:(NSNumber *)pause {
    if (!_deck || (!seconds && !pause)) return;
    if (_transport.ended || _transport.failed) {
        if ((!pause || pause.boolValue) && (!seconds || seconds.doubleValue >= _transport.duration - .01)) return;
        [self playPath:_path title:_displayName originalLanguage:_language paused:!pause || pause.boolValue];
    }
    double hold = !seconds && pause.boolValue ? self.positionSeconds : -1;
    if (seconds) MNSetSeek(&_transport, seconds.doubleValue);
    if (pause) MNSetPause(&_transport, pause.boolValue);
    [self refresh];
    if (hold > _transport.position && hold - _transport.position <= .25) _transport.position = hold;
}
- (void)refresh {
    if (!_deck) return;
    NSInteger state = _terminalState >= 0 ? _terminalState : _deck.state;
    double length = _deck.media.length.value.doubleValue / 1000.;
    NSNumber *timestamp = _deck.time.value;
    BOOL seekable = _deck.isSeekable;
    MNCommands commands = MNSample(&_transport, (int)state, _deck.isPlaying, _deck.canPause, seekable,
                                   timestamp ? timestamp.doubleValue / 1000. : -1, length, CACurrentMediaTime());
    if (commands.seek >= 0) {
        Class<MNClock> clock = (Class<MNClock>)NSClassFromString(@"VLCTime");
        _deck.time = [clock timeWithNumber:@(llround(commands.seek * 1000.))];
    }
    if (commands.pause == MNPause) [_deck pause];
    else if (commands.pause == MNResume) [_deck play];
    _play.enabled = !_guest && (_transport.started || _transport.ended || _transport.failed);
    _play.title = _transport.ended ? @"Replay" : _transport.failed ? @"Retry" : _transport.paused ? @"Play" : @"Pause";
    _seek.enabled = !_guest && seekable && _transport.duration > 0;
    if (!_seek.cell.isHighlighted) _seek.doubleValue = _transport.duration > 0 ? MIN(1, _transport.position / _transport.duration) : 0;
    _clock.stringValue = [NSString stringWithFormat:@"%@ / %@", MNTime(_transport.position), MNTime(_transport.duration)];
    _message.stringValue = _transport.failed ? @"Playback failed. Check that this movie finished downloading."
        : !_transport.started && !_transport.ended ? @"Opening movie…" : @"";
    [self updateMenu:_audio label:@"Audio" names:_deck.audioTrackNames ids:_deck.audioTrackIndexes selected:_deck.currentAudioTrackIndex];
    [self updateMenu:_subs label:@"Subtitles" names:_deck.videoSubTitlesNames ids:_deck.videoSubTitlesIndexes selected:_deck.currentVideoSubTitleIndex];
}

- (void)updateMenu:(NSPopUpButton *)menu label:(NSString *)label names:(NSArray *)names ids:(NSArray *)ids selected:(int)selected {
    NSArray *key = @[names ?: @[], ids ?: @[]];
    NSArray *old = menu == _audio ? _audioSignature : _subtitleSignature;
    if (![old isEqual:key]) {
        if (menu == _audio) _audioSignature = key; else _subtitleSignature = key;
        [menu removeAllItems];
        NSUInteger count = MIN(names.count, ids.count);
        for (NSUInteger i = 0; i < count; i++) {
            int track = [ids[i] intValue];
            NSString *name = track < 0 ? @"Off" : [names[i] description];
            NSMenuItem *item = [[NSMenuItem alloc] initWithTitle:[NSString stringWithFormat:@"%@ · %@",label,name] action:nil keyEquivalent:@""];
            item.tag = track;
            [menu.menu addItem:item];
        }
        if (count == 0) [menu addItemWithTitle:label];
        menu.enabled = count > 0;
    }
    if (menu.enabled) [menu selectItemWithTag:selected];
}

- (void)toggle:(id)sender {
    if (_guest || !_deck) return;
    [self applySeek:nil pause:@(!_transport.ended && !_transport.failed && _deck.isPlaying)];
}
- (void)friends:(id)sender { if (self.onPanel) self.onPanel(@"friends"); }
- (void)room:(id)sender { if (self.onPanel) self.onPanel(@"room"); }
- (void)youtube:(id)sender { if (self.onPanel) self.onPanel(@"youtube"); }
- (void)scrub:(NSSlider *)sender { [self seekSeconds:sender.doubleValue * _transport.duration]; }
- (void)audio:(NSPopUpButton *)sender { _deck.currentAudioTrackIndex = (int)sender.selectedTag; }
- (void)subtitles:(NSPopUpButton *)sender { _deck.currentVideoSubTitleIndex = (int)sender.selectedTag; }
- (void)volume:(NSSlider *)sender { _deck.audio.volume = sender.intValue; }
- (void)fullscreen:(id)sender { [_surface.window toggleFullScreen:sender]; }
- (void)close:(id)sender { if (self.onClose) self.onClose(); else [self stop]; }
- (void)stop {
    [_timer invalidate]; _timer = nil;
    if (_stateObserver) [NSNotificationCenter.defaultCenter removeObserver:_stateObserver];
    _stateObserver = nil;
    if (_timeObserver) [NSNotificationCenter.defaultCenter removeObserver:_timeObserver];
    _timeObserver = nil;
    id<MNDeck> old = _deck;
    _deck = nil;
    MNRetire(old);
    [_canvas removeFromSuperview]; _canvas = nil;
    _transport = MNNewTransport(true);
}
- (void)dealloc {
    [_timer invalidate];
    if (_stateObserver) [NSNotificationCenter.defaultCenter removeObserver:_stateObserver];
    if (_timeObserver) [NSNotificationCenter.defaultCenter removeObserver:_timeObserver];
    MNRetire(_deck);
}
@end
