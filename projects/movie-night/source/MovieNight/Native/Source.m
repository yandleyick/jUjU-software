#import "Source.h"
#import "Palette.h"
static NSString * const baseURL = @"https://rutracker.org/forum/";
static BOOL trusted(NSURL *url) {
    return [url.scheme.lowercaseString isEqual:@"https"] && [url.host.lowercaseString isEqual:@"rutracker.org"] && !url.user && !url.password && (!url.port || url.port.intValue == 443) && [url.path hasPrefix:@"/forum/"];
}
@interface MNSource ()
@property (nonatomic,strong) WKWebView *browser;
@property (nonatomic,weak) NSView *host;
@property (nonatomic,strong) NSWindow *sheet;
@property (nonatomic,strong) NSButton *closeButton;
@property (nonatomic, copy, readwrite) NSString *account;
@property (nonatomic, readwrite) BOOL checking;
@property (nonatomic,strong) NSDate *nextRead;
@property (nonatomic,copy) NSString *fetchScript;
@end
@implementation MNSource
- (instancetype)init {
    if (!(self = [super init])) return nil;
    _account = @""; _checking = YES;
    WKWebViewConfiguration *config = [WKWebViewConfiguration new];
    config.websiteDataStore = WKWebsiteDataStore.defaultDataStore;
    _browser = [[WKWebView alloc] initWithFrame:NSMakeRect(0,0,700,520) configuration:config];
    _browser.navigationDelegate = self;
    NSURL *script = [NSBundle.mainBundle URLForResource:@"read-source" withExtension:@"js"];
    _fetchScript = [NSString stringWithContentsOfURL:script encoding:NSUTF8StringEncoding error:nil];
    [_browser loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:[baseURL stringByAppendingString:@"index.php"]]]];
    return self;
}
- (void)webView:(WKWebView *)web decidePolicyForNavigationAction:(WKNavigationAction *)a decisionHandler:(void (^)(WKNavigationActionPolicy))done {
    done(trusted(a.request.URL) && a.targetFrame ? WKNavigationActionPolicyAllow : WKNavigationActionPolicyCancel);
}
- (void)webView:(WKWebView *)web didFinishNavigation:(WKNavigation *)nav {
    if (!trusted(web.URL)) return;
    [web evaluateJavaScript:@"(document.getElementById('logged-in-username')?.textContent || '').trim().slice(0,100)" inFrame:nil inContentWorld:WKContentWorld.defaultClientWorld completionHandler:^(id value, NSError *err) {
        if (err) { self.checking = NO; if (self.changed) self.changed(); return; }
        self.account = [value isKindOfClass:NSString.class] ? value : @"";
        self.checking = NO;
        if (self.account.length && self.sheet.sheetParent) [self dismiss:nil];
        if (self.changed) self.changed();
    }];
}
- (void)webView:(WKWebView *)web didFailProvisionalNavigation:(WKNavigation *)nav withError:(NSError *)err {
    if (err.code == NSURLErrorCancelled) return;
    self.checking = NO; if (self.changed) self.changed();
}
- (void)webView:(WKWebView *)web didFailNavigation:(WKNavigation *)nav withError:(NSError *)err {
    [self webView:web didFailProvisionalNavigation:nav withError:err];
}
- (void)webViewWebContentProcessDidTerminate:(WKWebView *)web {
    self.account = @""; self.checking=YES; if (self.changed) self.changed();
    [web loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:[baseURL stringByAppendingString:@"index.php"]]]];
}
- (void)mountInView:(NSView *)parent {
    self.host=parent;
    [self.browser removeFromSuperview]; self.browser.frame=NSMakeRect(0,0,1,1);
    self.browser.autoresizingMask=NSViewNotSizable;
    self.browser.accessibilityHidden=YES;
    [parent addSubview:self.browser positioned:NSWindowBelow relativeTo:nil];
}
- (void)signInIn:(NSWindow *)parent {
    if (self.sheet.sheetParent) return;
    if (!self.sheet) {
        self.sheet = [[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,700,564) styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
        self.sheet.title = @"RuTracker"; self.sheet.delegate = self;
        self.sheet.titlebarAppearsTransparent=YES; self.sheet.backgroundColor=MNCreamColor();
        NSView *content = self.sheet.contentView;
        self.closeButton = [NSButton buttonWithTitle:@"Done" target:self action:@selector(dismiss:)];
        self.closeButton.frame = NSMakeRect(622,527,66,28); self.closeButton.autoresizingMask=NSViewMinXMargin | NSViewMinYMargin;
        self.closeButton.keyEquivalent=@"\e"; [content addSubview:self.closeButton];
    }
    [self.browser removeFromSuperview]; self.browser.frame=NSMakeRect(0,0,700,520);
    self.browser.autoresizingMask=NSViewWidthSizable | NSViewHeightSizable;
    self.browser.accessibilityHidden=NO;
    [self.sheet.contentView addSubview:self.browser positioned:NSWindowBelow relativeTo:self.closeButton];
    [parent beginSheet:self.sheet completionHandler:nil];
    NSString *target = [baseURL stringByAppendingString:self.account.length ? @"index.php" : @"login.php"];
    [self.browser loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:target]]];
}
- (void)dismiss:(id)sender {
    [self.sheet.sheetParent endSheet:self.sheet]; [self.sheet orderOut:nil];
    if (self.host) [self mountInView:self.host];
}
- (void)fetch:(NSString *)raw bytes:(BOOL)bytes completion:(void (^)(id, NSString *))completion {
    NSURL *url = [NSURL URLWithString:raw];
    NSArray *paths = bytes ? @[@"/forum/dl.php"] : @[@"/forum/tracker.php", @"/forum/viewtopic.php"];
    if (!trusted(url) || ![paths containsObject:url.path] || raw.length > 8192 || !self.fetchScript.length) { completion(nil, @"Unsupported source request."); return; }
    if (!self.account.length || !trusted(self.browser.URL)) { completion(nil, @"Sign in to RuTracker."); return; }
    if (self.nextRead.timeIntervalSinceNow > 0) { completion(nil, @"RuTracker is busy. Try again shortly."); return; }
    [self.browser callAsyncJavaScript:self.fetchScript arguments:@{@"address":raw,@"asBytes":@(bytes)} inFrame:nil inContentWorld:WKContentWorld.defaultClientWorld completionHandler:^(id value,NSError *error) {
        NSDictionary *r = [value isKindOfClass:NSDictionary.class] ? value : nil;
        if ([r[@"signIn"] boolValue]) {
            self.account = @""; if (self.changed) self.changed(); completion(nil,@"Sign in to RuTracker."); return;
        }
        if ([r[@"retry"] doubleValue] > 0) self.nextRead = [NSDate dateWithTimeIntervalSinceNow:[r[@"retry"] doubleValue]];
        if (error || ![r[@"data"] isKindOfClass:NSString.class]) { completion(nil,r[@"error"] ?: @"RuTracker could not be reached. Please retry."); return; }
        completion(r[@"data"],nil);
    }];
}
@end
