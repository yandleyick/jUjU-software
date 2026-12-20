#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <signal.h>
#import "Player.h"
#import "Palette.h"
#import "Service.h"
#import "Source.h"
#import "Together.h"

typedef void (^Reply)(id result, NSString *error);
@interface MovieNight : NSObject <NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate, NSWindowDelegate>
@property (nonatomic,strong) NSWindow *window;
@property (nonatomic,strong) WKWebView *ui;
@property (nonatomic,strong) NSURL *index;
@property (nonatomic,strong) MNPlayer *player;
@property (nonatomic,strong) MNSource *source;
@property (nonatomic,strong) MNService *service;
@property (nonatomic,strong) MNTogetherPanel *together;
@property (nonatomic,strong) NSMutableDictionary<NSString *,Reply> *pending;
@property (nonatomic,copy) NSString *playingID, *playSession;
@property (nonatomic,copy) NSDictionary *badge;
@property NSUInteger watchEpoch, selectionEpoch;
@property BOOL ended, quitting, playing, tickBusy, badgeBusy, registeredMedia;
@end
@implementation MovieNight
- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    self.pending=[NSMutableDictionary dictionary];
    NSApp.appearance=[NSAppearance appearanceNamed:NSAppearanceNameAqua];
    [self makeMenu];
    self.window=[[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,1170,788)
        styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|NSWindowStyleMaskMiniaturizable|NSWindowStyleMaskResizable
        backing:NSBackingStoreBuffered defer:NO];
    self.window.title=@"movie night"; self.window.titleVisibility=NSWindowTitleHidden;
    self.window.titlebarAppearsTransparent=YES; self.window.backgroundColor=MNCreamColor();
    self.window.minSize=NSMakeSize(620,480); self.window.delegate=self; self.window.releasedWhenClosed=NO;
    self.window.collectionBehavior=NSWindowCollectionBehaviorPrimary | NSWindowCollectionBehaviorFullScreenPrimary;
    self.window.tabbingMode=NSWindowTabbingModeDisallowed;
    [self.window center]; [self.window setFrameAutosaveName:@"movie-night-window"];
    WKWebViewConfiguration *config=[WKWebViewConfiguration new];
    config.websiteDataStore=WKWebsiteDataStore.nonPersistentDataStore;
    [config.userContentController addScriptMessageHandler:self name:@"movieNight"];
    NSView *root=self.window.contentView;
    self.ui=[[WKWebView alloc] initWithFrame:root.bounds configuration:config];
    self.ui.underPageBackgroundColor=MNCreamColor();
    self.ui.autoresizingMask=NSViewWidthSizable|NSViewHeightSizable; self.ui.navigationDelegate=self;
    [root addSubview:self.ui];
    self.source=[MNSource new]; [self.source mountInView:root]; self.service=[MNService new];
    __weak MovieNight *owner=self;
    self.together=[[MNTogetherPanel alloc] initWithOwner:self.window];
    self.together.action=^(NSString *action, NSDictionary *args, MNPanelReply reply) {
        [owner panelAction:action args:args reply:reply];
    };
    self.service.receive=^(NSDictionary *packet) { [owner received:packet]; };
    self.service.ended=^{
        MovieNight *app=owner; app.ended=YES;
        if ([app.badge[@"inRoom"] boolValue]) [app.player applySeek:nil pause:@YES];
        [app applyBadge:@{}];
        NSArray<Reply> *blocks=app.pending.allValues; [app.pending removeAllObjects];
        for (Reply block in blocks) block(nil,@"The movie service stopped. Reopen movie night.");
        if (app.quitting) [NSApp replyToApplicationShouldTerminate:YES];
    };
    NSError *failure=nil;
    if (![self.service start:&failure]) self.ended=YES;
    self.source.changed=^{ MovieNight *app=owner; [app setServiceAccount]; [app event:@"status" data:[app status]]; };
    [self setServiceAccount];
    NSURL *web=[NSBundle.mainBundle.resourceURL URLByAppendingPathComponent:@"Web" isDirectory:YES];
    self.index=[web URLByAppendingPathComponent:@"index.html"]; [self.ui loadFileURL:self.index allowingReadAccessToURL:web];
    [self.window makeKeyAndOrderFront:nil]; [NSApp activate];
    [NSTimer scheduledTimerWithTimeInterval:10 repeats:YES block:^(NSTimer *timer) { [owner savePosition]; }];
    [NSTimer scheduledTimerWithTimeInterval:1 repeats:YES block:^(NSTimer *timer) {
        if (!owner.registeredMedia) [owner refreshBadge];
    }];
    [self refreshBadge];
}
- (void)makeMenu {
    NSMenu *bar=[NSMenu new]; NSMenuItem *app=[NSMenuItem new]; [bar addItem:app];
    NSMenu *menu=[[NSMenu alloc] initWithTitle:@"movie night"]; app.submenu=menu;
    [menu addItemWithTitle:@"About movie night" action:@selector(orderFrontStandardAboutPanel:) keyEquivalent:@""];
    [menu addItem:NSMenuItem.separatorItem]; [menu addItemWithTitle:@"Hide movie night" action:@selector(hide:) keyEquivalent:@"h"];
    [menu addItemWithTitle:@"Quit movie night" action:@selector(terminate:) keyEquivalent:@"q"];
    NSMenuItem *file=[NSMenuItem new]; [bar addItem:file]; file.submenu=[[NSMenu alloc] initWithTitle:@"File"];
    NSMenuItem *open=[file.submenu addItemWithTitle:@"Open Movie…" action:@selector(openFromMenu:) keyEquivalent:@"o"]; open.target=self;
    [file.submenu addItemWithTitle:@"Close Window" action:@selector(performClose:) keyEquivalent:@"w"];
    NSMenuItem *edit=[NSMenuItem new]; [bar addItem:edit]; edit.submenu=[[NSMenu alloc] initWithTitle:@"Edit"];
    [edit.submenu addItemWithTitle:@"Cut" action:@selector(cut:) keyEquivalent:@"x"]; [edit.submenu addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];
    [edit.submenu addItemWithTitle:@"Paste" action:@selector(paste:) keyEquivalent:@"v"]; [edit.submenu addItemWithTitle:@"Select All" action:@selector(selectAll:) keyEquivalent:@"a"];
    NSMenuItem *watch=[NSMenuItem new]; [bar addItem:watch]; watch.submenu=[[NSMenu alloc] initWithTitle:@"Watch"];
    [watch.submenu addItemWithTitle:@"Friends and Invitations…" action:@selector(showFriends:) keyEquivalent:@"k"].target=self;
    [watch.submenu addItemWithTitle:@"Watch Together…" action:@selector(showRoom:) keyEquivalent:@"r"].target=self;
    [watch.submenu addItemWithTitle:@"Import from YouTube…" action:@selector(showYouTube:) keyEquivalent:@"u"].target=self;
    NSMenuItem *window=[NSMenuItem new]; [bar addItem:window]; window.submenu=[[NSMenu alloc] initWithTitle:@"Window"];
    [window.submenu addItemWithTitle:@"Minimize" action:@selector(performMiniaturize:) keyEquivalent:@"m"];
    [window.submenu addItemWithTitle:@"Zoom" action:@selector(performZoom:) keyEquivalent:@""];
    NSApp.windowsMenu=window.submenu; NSApp.mainMenu=bar;
}
- (NSDictionary *)status { return @{@"signedIn":@(self.source.account.length>0),@"account":self.source.account ?: @"", @"checking":@(self.source.checking), @"badge":self.badge ?: @{}}; }
- (void)setServiceAccount { [self request:@"session" params:@{@"account":self.source.account ?: @""} done:nil]; }
- (void)request:(NSString *)method params:(NSDictionary *)p done:(Reply)done {
    if (self.ended || !self.service.running) { if (done) done(nil,@"The movie service could not start. Reopen movie night."); return; }
    NSString *key=NSUUID.UUID.UUIDString;
    if (done) self.pending[key]=done;
    [self.service send:@{@"id":key,@"method":method,@"params":p ?: @{}}];
}
- (void)received:(NSDictionary *)p {
    NSString *fetch=p[@"fetchId"];
    if (fetch) {
        [self.source fetch:p[@"url"] bytes:[p[@"bytes"] boolValue] completion:^(id data,NSString *error) {
            [self.service send:error ? @{@"fetchId":fetch,@"error":error} : @{@"fetchId":fetch,@"data":data ?: @""}];
        }]; return;
    }
    if ([p[@"eventName"] isEqual:@"ready"]) {
        [self event:@"libraryChanged" data:@{}];
        if (!self.playing && !self.quitting && self.window.keyWindow && !self.together.visible) {
            NSUInteger selected=self.selectionEpoch;
            [self request:@"watchBadge" params:nil done:^(id badge, NSString *error){
                if (!error && ![badge[@"inRoom"] boolValue] && selected==self.selectionEpoch &&
                    !self.playing && !self.quitting && !self.together.visible && self.window.keyWindow && !self.window.attachedSheet)
                    [self playLibrary:p[@"payload"][@"id"] done:nil];
            }];
        }
        return;
    }
    NSString *key=p[@"id"]; if (!key) return;
    Reply reply=self.pending[key]; [self.pending removeObjectForKey:key]; if(reply) reply(p[@"result"],p[@"error"]);
}
- (void)event:(NSString *)name data:(id)data {
    [self.ui callAsyncJavaScript:@"window.movieNightEvent?.(name,data)" arguments:@{@"name":name,@"data":data ?: NSNull.null} inFrame:nil inContentWorld:WKContentWorld.pageWorld completionHandler:nil];
}
- (void)uiReply:(NSString *)key result:(id)result error:(NSString *)error {
    NSDictionary *packet=error ? @{@"id":key,@"error":error} : @{@"id":key,@"result":result ?: @{}};
    [self.ui callAsyncJavaScript:@"window.movieNightReply?.(packet)" arguments:@{@"packet":packet} inFrame:nil inContentWorld:WKContentWorld.pageWorld completionHandler:nil];
}
- (void)userContentController:(WKUserContentController *)controller didReceiveScriptMessage:(WKScriptMessage *)message {
    if (message.webView != self.ui || !message.frameInfo.mainFrame || !message.frameInfo.request.URL.isFileURL ||
        ![message.frameInfo.request.URL.standardizedURL.path isEqual:self.index.standardizedURL.path]) return;
    NSDictionary *body=[message.body isKindOfClass:NSDictionary.class]? message.body:nil;
    NSString *key=body[@"id"], *method=body[@"method"];
    if (![key isKindOfClass:NSString.class] || key.length>96 || ![method isKindOfClass:NSString.class]) return;
    NSDictionary *p=[body[@"params"] isKindOfClass:NSDictionary.class] ? body[@"params"] : @{};
    Reply reply=^(id result,NSString *error){[self uiReply:key result:result error:error];};
    if ([method isEqual:@"status"]) { reply([self status],nil); return; }
    if ([method isEqual:@"showTogether"]) { [self.together show:p[@"section"]]; reply(@{},nil); return; }
    if ([method isEqual:@"signIn"]) { [self.source signInIn:self.window]; reply(@{},nil); return; }
    if ([method isEqual:@"openFile"]) { [self openFile:reply]; return; }
    if ([method isEqual:@"play"]) { [self playLibrary:p[@"id"] done:reply]; return; }
    if (![@[@"shelf",@"download",@"cancel",@"jobs",@"library"] containsObject:method]) { reply(nil,@"Unknown action."); return; }
    if (([method isEqual:@"shelf"] || [method isEqual:@"download"]) && !self.source.account.length) { reply(nil,@"Sign in to RuTracker."); return; }
    [self request:method params:p done:reply];
}
- (void)webView:(WKWebView *)view decidePolicyForNavigationAction:(WKNavigationAction *)act decisionHandler:(void (^)(WKNavigationActionPolicy))done {
    BOOL local=act.targetFrame.mainFrame && act.request.URL.isFileURL && [act.request.URL.standardizedURL.path isEqual:self.index.standardizedURL.path];
    done(local ? WKNavigationActionPolicyAllow : WKNavigationActionPolicyCancel);
}
- (void)webViewWebContentProcessDidTerminate:(WKWebView *)view {
    if (view==self.ui && !self.quitting) [view reload];
}
- (void)showFriends:(id)sender { [self.together show:@"friends"]; }
- (void)showRoom:(id)sender { [self.together show:@"room"]; }
- (void)showYouTube:(id)sender { [self.together show:@"youtube"]; }
- (void)openFromMenu:(id)sender { [self.together hide]; [self openFile:nil]; }
- (void)panelAction:(NSString *)action args:(NSDictionary *)args reply:(MNPanelReply)reply {
    if ([action isEqual:@"openFile"]) {
        [self.together hide]; [self openFile:reply]; return;
    }
    if ([action isEqual:@"library"]) {
        [self.together hide];
        if (self.playing) [self detachPlayer:YES];
        [self event:@"showLibrary" data:@{}]; reply(@{},nil); return;
    }
    if ([action isEqual:@"leave"]) [self invalidateSync];
    NSUInteger selected=self.selectionEpoch;
    [self request:@"together" params:@{@"action":action,@"args":args} done:^(id result, NSString *error) {
        if (error) { reply(nil,error); return; }
        if (self.quitting) return;
        NSString *kind=result[@"kind"];
        if ([kind isEqual:@"discord"]) {
            NSURL *url=[NSURL URLWithString:result[@"url"]];
            BOOL trusted=[url.scheme.lowercaseString isEqual:@"https"] && [url.host.lowercaseString isEqual:@"discord.com"] &&
                !url.user && !url.password && (!url.port || url.port.integerValue==443);
            BOOL opened=trusted && [NSWorkspace.sharedWorkspace openURL:url];
            reply(@{},opened ? nil : @"Couldn’t open Discord in your browser.");
        } else if ([kind isEqual:@"imported"]) {
            [self event:@"libraryChanged" data:@{}];
            // A long import must not interrupt a newer movie or revive a hidden window.
            if (selected!=self.selectionEpoch || !self.together.visible || NSApp.hidden || self.window.miniaturized) {
                reply(@{},nil); return;
            }
            [self playLibrary:result[@"id"] done:^(id result, NSString *error) {
                reply(result,error);
                if (!error) [self.together hide];
            }];
        } else if ([kind isEqual:@"result"]) reply(result[@"value"],nil);
        else reply(nil,@"The movie service returned an incomplete response.");
        if (![action isEqual:@"state"]) [self refreshBadge];
    }];
}
- (void)applyBadge:(NSDictionary *)badge {
    if (![badge isKindOfClass:NSDictionary.class] || [self.badge isEqual:badge]) return;
    self.badge=badge;
    [self.player applyBadge:badge];
    NSInteger count=[badge[@"count"] integerValue];
    NSApp.dockTile.badgeLabel=count>0 ? (count>99 ? @"99+" : @(count).stringValue) : nil;
    [self event:@"badge" data:badge];
}
- (void)invalidateSync {
    self.watchEpoch++; self.tickBusy=NO; self.badgeBusy=NO;
}
- (void)refreshBadge {
    if (self.ended || self.quitting || self.badgeBusy) return;
    self.badgeBusy=YES;
    NSUInteger epoch=self.watchEpoch;
    [self request:@"watchBadge" params:nil done:^(id badge, NSString *error){
        if (epoch!=self.watchEpoch) return;
        self.badgeBusy=NO;
        if (!error) [self applyBadge:badge];
    }];
}
- (void)tick {
    if (self.ended || self.quitting || !self.registeredMedia || self.tickBusy || !self.playSession) return;
    self.tickBusy=YES;
    NSUInteger epoch=self.watchEpoch;
    BOOL available=self.window.visible && !self.window.miniaturized && !NSApp.hidden;
    NSDictionary *sample=@{@"session":self.playSession,@"position":@(self.player.positionSeconds),
        @"duration":@(self.player.durationSeconds),@"paused":@(self.player.paused),@"ready":@(available && self.player.ready)};
    [self request:@"watchTick" params:sample done:^(id tick, NSString *error){
        if (epoch!=self.watchEpoch) return;
        self.tickBusy=NO;
        if (error) {
            if ([self.badge[@"inRoom"] boolValue]) [self.player applySeek:nil pause:@YES];
            return;
        }
        [self applyBadge:tick[@"badge"]];
        if (NSApp.hidden || self.window.miniaturized || !self.window.visible) return;
        NSNumber *seek=[tick[@"seek"] isKindOfClass:NSNumber.class] ? tick[@"seek"] : nil;
        NSNumber *pause=[tick[@"pause"] isKindOfClass:NSNumber.class] ? tick[@"pause"] : nil;
        [self.player applySeek:seek pause:pause];
    }];
}
- (void)openFile:(Reply)done {
    if(self.window.attachedSheet) { if(done) done(nil,@"Close the current sheet first."); return; }
    if (self.window.miniaturized) [self.window deminiaturize:nil];
    if (!self.window.visible) [self.window makeKeyAndOrderFront:nil];
    NSUInteger selected=++self.selectionEpoch;
    NSOpenPanel *panel=NSOpenPanel.openPanel; panel.canChooseDirectories=NO; panel.allowsMultipleSelection=NO; panel.prompt=@"Play";
    NSMutableArray<UTType *> *formats=[NSMutableArray array];
    for (NSString *extension in @[@"mkv",@"mp4",@"m4v",@"mov",@"webm",@"avi",@"ts",@"m2ts"]) {
        UTType *type=[UTType typeWithFilenameExtension:extension];
        if (type) [formats addObject:type];
    }
    panel.allowedContentTypes=formats;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse response){
        if(response==NSModalResponseOK && selected==self.selectionEpoch && !self.quitting)
            [self showPlayer:panel.URL.path item:nil title:nil language:nil position:0];
        if(done) done(@{@"cancelled":@(response!=NSModalResponseOK)},nil);
    }];
}
- (void)playLibrary:(NSString *)key done:(Reply)done {
    if (![key isKindOfClass:NSString.class]) { if(done) done(nil,@"Choose a movie from your library."); return; }
    NSUInteger selected=++self.selectionEpoch;
    [self request:@"play" params:@{@"id":key} done:^(id row,NSString *error){
        if (selected!=self.selectionEpoch || self.quitting) { if(done) done(@{},nil); return; }
        if(!error) [self showPlayer:row[@"path"] item:row[@"id"] title:row[@"title"] language:row[@"language"] position:[row[@"position"] doubleValue]];
        if(done) done(error ? nil : @{},error);
    }];
}
- (void)showPlayer:(NSString *)path item:(NSString *)key title:(NSString *)title language:(NSString *)lang position:(double)seconds {
    if (self.playing) [self detachPlayer:NO];
    [self invalidateSync];
    NSView *root=self.window.contentView;
    if (!self.player) {
        self.player=[[MNPlayer alloc] initWithFrame:root.bounds];
        self.player.view.autoresizingMask=NSViewWidthSizable|NSViewHeightSizable;
        __weak MovieNight *owner=self; self.player.onClose=^{[owner closePlayer];};
        self.player.onPanel=^(NSString *section){ [owner.together show:section]; };
        self.player.onSample=^{ [owner tick]; };
    }
    self.playingID=key; self.playing=YES; self.player.view.frame=root.bounds;
    self.ui.hidden=YES; [root addSubview:self.player.view];
    NSString *session=NSUUID.UUID.UUIDString;
    self.playSession=session;
    NSDictionary *media=key ? @{@"session":session,@"id":key} : @{@"session":session,@"path":path};
    [self request:@"watchMedia" params:media done:^(id badge, NSString *error) {
        if (![session isEqual:self.playSession] || self.quitting) return;
        self.registeredMedia=!error;
        if (!error) [self applyBadge:badge];
        else {
            // A file removed during the picker hand-off must not leave a room
            // broadcasting the previously selected movie's last position.
            [self request:@"watchMedia" params:@{} done:nil];
            [self refreshBadge];
        }
        [self.player applyBadge:self.badge ?: @{}];
        BOOL guest=[self.badge[@"guest"] boolValue];
        BOOL pause=guest || NSApp.hidden || self.window.miniaturized || !self.window.visible;
        [self.player playPath:path title:title originalLanguage:lang paused:pause];
        if (!guest && seconds>0) [self.player seekSeconds:seconds];
        [self tick];
    }];
}
- (void)savePosition {
    if (!self.playing || !self.playingID.length || self.player.durationSeconds<=0) return;
    [self request:@"position" params:@{@"id":self.playingID,@"duration":@(self.player.durationSeconds),@"position":@(self.player.positionSeconds)} done:nil];
}
- (void)detachPlayer:(BOOL)clearMedia {
    [self invalidateSync]; self.playSession=nil; self.registeredMedia=NO;
    [self savePosition]; [self.player stop]; self.playing=NO; self.playingID=nil;
    [self.player.view removeFromSuperview]; self.ui.hidden=NO; [self.window makeFirstResponder:self.ui];
    if (clearMedia) [self request:@"watchMedia" params:@{} done:nil];
}
- (void)leaveRoom {
    [self invalidateSync];
    [self request:@"together" params:@{@"action":@"leave",@"args":@{}} done:^(id result, NSString *error) {
        [self refreshBadge];
    }];
}
- (void)closePlayer {
    self.selectionEpoch++;
    [self leaveRoom];
    if (self.playing) [self detachPlayer:YES];
}
- (void)suspend {
    self.selectionEpoch++;
    [self.together hide];
    if (self.playing) { [self.player applySeek:nil pause:@YES]; [self savePosition]; }
    [self leaveRoom];
}
- (void)applicationWillHide:(NSNotification *)notification { [self suspend]; }
- (void)windowWillMiniaturize:(NSNotification *)notification { [self suspend]; }
- (BOOL)windowShouldClose:(NSWindow *)sender {
    [self.together hide]; [self closePlayer]; [sender orderOut:nil]; return NO;
}
- (BOOL)applicationShouldHandleReopen:(NSApplication *)app hasVisibleWindows:(BOOL)visible {
    if(!visible) [self.window makeKeyAndOrderFront:nil]; return YES;
}
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    if(self.ended || !self.service.running) return NSTerminateNow;
    self.quitting=YES; [self.together hide]; [self closePlayer]; [self.service finish];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_SEC),dispatch_get_main_queue(),^{ if(self.quitting&&!self.ended) [NSApp replyToApplicationShouldTerminate:YES]; });
    return NSTerminateLater;
}
@end

int main(int argc,const char *argv[]) {
    @autoreleasepool {
        signal(SIGPIPE,SIG_IGN);
        NSApplication *app=NSApplication.sharedApplication; [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        __attribute__((objc_precise_lifetime)) MovieNight *delegate=[MovieNight new]; app.delegate=delegate; [app run];
    }
    return 0;
}
