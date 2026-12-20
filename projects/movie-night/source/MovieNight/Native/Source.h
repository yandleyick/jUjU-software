#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>
@interface MNSource : NSObject <WKNavigationDelegate, NSWindowDelegate>
@property (nonatomic, copy, readonly) NSString *account;
@property (nonatomic, readonly) BOOL checking;
@property (nonatomic, copy) void (^changed)(void);
- (void)mountInView:(NSView *)parent;
- (void)signInIn:(NSWindow *)parent;
- (void)fetch:(NSString *)url bytes:(BOOL)bytes completion:(void (^)(id, NSString *))completion;
@end
