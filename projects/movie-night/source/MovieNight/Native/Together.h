#import <Cocoa/Cocoa.h>

typedef void (^MNPanelReply)(id result, NSString *error);

// This window owns its own web process data store. None of the gallery's
// account, download, file or playback RPCs are exposed to its document.
@interface MNTogetherPanel : NSObject
- (instancetype)initWithOwner:(NSWindow *)owner;
@property (nonatomic,copy) void (^action)(NSString *, NSDictionary *, MNPanelReply);
@property (nonatomic,readonly) BOOL visible;
- (void)show:(NSString *)section;
- (void)hide;
@end
