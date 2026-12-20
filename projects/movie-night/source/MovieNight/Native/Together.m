#import "Together.h"
#import "Palette.h"
#import <WebKit/WebKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>

@interface MNTogetherPanel () <WKScriptMessageHandler, WKNavigationDelegate, NSWindowDelegate>
@property (nonatomic,weak) NSWindow *owner;
@property (nonatomic,strong) NSWindow *panel;
@property (nonatomic,strong) WKWebView *web;
@property (nonatomic,strong) NSURL *document;
@property (nonatomic,copy) NSString *section;
@property (nonatomic) NSUInteger generation;
@property (nonatomic) BOOL loaded;
@end

@implementation MNTogetherPanel
- (instancetype)initWithOwner:(NSWindow *)owner {
    if (!(self = [super init])) return nil;
    _owner = owner;
    _document = [NSBundle.mainBundle.resourceURL URLByAppendingPathComponent:@"Web/together.html"];
    return self;
}
- (BOOL)visible { return self.panel.isVisible; }
- (void)show:(NSString *)section {
    self.section = [@[@"friends", @"room", @"youtube"] containsObject:section] ? section : @"friends";
    if (!self.panel) {
        self.panel = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 884, 688)
             styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable
             backing:NSBackingStoreBuffered defer:NO];
        self.panel.title = @"movie night";
        self.panel.releasedWhenClosed = NO;
        self.panel.delegate = self;
        self.panel.tabbingMode = NSWindowTabbingModeDisallowed;
        self.panel.collectionBehavior = NSWindowCollectionBehaviorAuxiliary |
            NSWindowCollectionBehaviorFullScreenAuxiliary | NSWindowCollectionBehaviorMoveToActiveSpace;
        self.panel.titlebarAppearsTransparent = YES;
        self.panel.backgroundColor = MNCreamColor();
        self.panel.contentMinSize = NSMakeSize(460, 460);
        [self.panel center];
        [self.panel setFrameAutosaveName:@"movie-night-together"];
        WKWebViewConfiguration *config = [WKWebViewConfiguration new];
        config.websiteDataStore = WKWebsiteDataStore.nonPersistentDataStore;
        // Match the native chrome before the deferred shared script runs.
        [config.userContentController addUserScript:[[WKUserScript alloc]
            initWithSource:@"document.documentElement?.classList.add('mac')"
            injectionTime:WKUserScriptInjectionTimeAtDocumentStart forMainFrameOnly:YES
            inContentWorld:WKContentWorld.defaultClientWorld]];
        [config.userContentController addScriptMessageHandler:self name:@"together"];
        NSView *root = self.panel.contentView;
        self.web = [[WKWebView alloc] initWithFrame:root.bounds configuration:config];
        self.web.underPageBackgroundColor = MNCreamColor();
        self.web.navigationDelegate = self;
        self.web.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
        [root addSubview:self.web];
    }
    if (self.owner.miniaturized) [self.owner deminiaturize:nil];
    if (!self.owner.visible) [self.owner makeKeyAndOrderFront:nil];
    if (!self.panel.parentWindow) [self.owner addChildWindow:self.panel ordered:NSWindowAbove];
    [self.panel makeKeyAndOrderFront:nil];
    if (self.loaded) [self send:@{@"section":self.section}];
    else if (!self.web.loading) [self load];
}
- (void)load {
    self.loaded = NO;
    self.generation++;
    [self.web loadFileURL:self.document allowingReadAccessToURL:self.document.URLByDeletingLastPathComponent];
}
- (void)hide {
    if (self.panel.attachedSheet) [self.panel endSheet:self.panel.attachedSheet returnCode:NSModalResponseCancel];
    if (self.panel.parentWindow) [self.owner removeChildWindow:self.panel];
    [self.panel orderOut:nil];
    if (self.owner.visible && !self.owner.miniaturized) [self.owner makeKeyWindow];
}
- (BOOL)windowShouldClose:(NSWindow *)sender { [self hide]; return NO; }
- (BOOL)isDocument:(NSURL *)url {
    return url.isFileURL && [url.standardizedURL.path isEqual:self.document.standardizedURL.path];
}
- (void)webView:(WKWebView *)web decidePolicyForNavigationAction:(WKNavigationAction *)nav
 decisionHandler:(void (^)(WKNavigationActionPolicy))done {
    BOOL allow = web == self.web && nav.targetFrame.mainFrame && [self isDocument:nav.request.URL];
    done(allow ? WKNavigationActionPolicyAllow : WKNavigationActionPolicyCancel);
}
- (void)webView:(WKWebView *)web didFinishNavigation:(WKNavigation *)navigation {
    if (![self isDocument:web.URL]) return;
    self.loaded = YES;
    [self send:@{@"section":self.section}];
}
- (void)webViewWebContentProcessDidTerminate:(WKWebView *)web {
    self.loaded = NO;
    if (self.visible) [self load];
}
- (void)webView:(WKWebView *)web didFailProvisionalNavigation:(WKNavigation *)navigation withError:(NSError *)failure {
    if (!self.visible || failure.code == NSURLErrorCancelled || self.panel.attachedSheet) return;
    self.loaded = NO;
    NSAlert *alert = [NSAlert new];
    alert.messageText = @"Couldn’t open Friends";
    alert.informativeText = @"Try opening this window again. If it still fails, reinstall movie night.";
    [alert beginSheetModalForWindow:self.panel completionHandler:^(NSModalResponse response){ [self hide]; }];
}
- (void)send:(NSDictionary *)packet {
    [self.web callAsyncJavaScript:@"window.togetherReceive?.(packet)" arguments:@{@"packet":packet}
                         inFrame:nil inContentWorld:WKContentWorld.pageWorld completionHandler:nil];
}
- (void)userContentController:(WKUserContentController *)controller didReceiveScriptMessage:(WKScriptMessage *)message {
    if (message.webView != self.web || !message.frameInfo.mainFrame || ![self isDocument:message.frameInfo.request.URL]) return;
    NSDictionary *body = [message.body isKindOfClass:NSDictionary.class] ? message.body : nil;
    NSString *key = body[@"id"], *action = body[@"action"];
    if (![key isKindOfClass:NSString.class] || !key.length || key.length > 64 ||
        ![action isKindOfClass:NSString.class] || !action.length || action.length > 64) return;
    NSDictionary *args = [body[@"args"] isKindOfClass:NSDictionary.class] ? body[@"args"] : @{};
    NSUInteger generation = self.generation;
    MNPanelReply reply = ^(id result, NSString *error) {
        if (generation != self.generation) return;
        [self send:error ? @{@"id":key, @"error":error} : @{@"id":key, @"result":result ?: @{}}];
    };
    if (![NSJSONSerialization isValidJSONObject:args] ||
        [NSJSONSerialization dataWithJSONObject:args options:0 error:nil].length > 256*1024) {
        reply(nil, @"This request is too large or incomplete."); return;
    }
    if (!self.visible && ![action isEqual:@"state"]) { reply(nil, @"Open Friends to continue."); return; }
    if ([action isEqual:@"close"]) { reply(@{}, nil); [self hide]; return; }
    if ([action isEqual:@"copy"] || [action isEqual:@"saveInvite"]) {
        NSString *text = args[@"text"];
        if (![text isKindOfClass:NSString.class] || !text.length) { reply(nil, @"Nothing to share yet."); return; }
        if ([action isEqual:@"copy"]) {
            NSPasteboard *clipboard = NSPasteboard.generalPasteboard;
            [clipboard clearContents];
            BOOL copied = [clipboard setString:text forType:NSPasteboardTypeString];
            reply(@{}, copied ? nil : @"Couldn’t copy to the clipboard.");
        } else [self saveInvite:text reply:reply];
        return;
    }
    if (self.action) self.action(action, args, reply);
}
- (void)saveInvite:(NSString *)text reply:(MNPanelReply)reply {
    if (self.panel.attachedSheet) { reply(nil, @"Finish the current save first."); return; }
    NSSavePanel *save = NSSavePanel.savePanel;
    save.nameFieldStringValue = @"Movie night invitation.txt";
    save.allowedContentTypes = @[UTTypePlainText];
    save.allowsOtherFileTypes = NO;
    save.canCreateDirectories = YES;
    [save beginSheetModalForWindow:self.panel completionHandler:^(NSModalResponse response) {
        if (response != NSModalResponseOK) { reply(@{@"cancelled":@YES}, nil); return; }
        // NSSavePanel asks for confirmation before allowing a replacement.
        BOOL saved = save.URL.isFileURL && [save.URL.pathExtension.lowercaseString isEqual:@"txt"] &&
            [text writeToURL:save.URL atomically:YES encoding:NSUTF8StringEncoding error:nil];
        reply(@{}, saved ? nil : @"Couldn’t save this invitation. Try another folder.");
    }];
}
@end
