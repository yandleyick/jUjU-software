#import <Cocoa/Cocoa.h>

NS_ASSUME_NONNULL_BEGIN

/// In-window macOS player for completed local movie files. Call on the main thread.
@interface MNPlayer : NSObject
- (instancetype)initWithFrame:(NSRect)bounds;
@property (nonatomic, readonly) NSView *view;
@property (nonatomic, copy, nullable) void (^onClose)(void);
@property (nonatomic, copy, nullable) void (^onPanel)(NSString *section);
@property (nonatomic, copy, nullable) void (^onSample)(void);
@property (nonatomic, readonly) double positionSeconds;
@property (nonatomic, readonly) double durationSeconds;
@property (nonatomic, readonly) BOOL paused;
@property (nonatomic, readonly) BOOL ready;
- (void)playPath:(NSString *)path title:(nullable NSString *)title originalLanguage:(nullable NSString *)language paused:(BOOL)paused;
- (void)applySeek:(nullable NSNumber *)seconds pause:(nullable NSNumber *)pause;
- (void)applyBadge:(NSDictionary *)badge;
- (void)seekSeconds:(double)seconds;
- (void)stop;
@end

NS_ASSUME_NONNULL_END
