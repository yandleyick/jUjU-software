#import <Foundation/Foundation.h>
@interface MNService : NSObject
@property (nonatomic,copy) void (^receive)(NSDictionary *);
@property (nonatomic,copy) void (^ended)(void);
- (BOOL)start:(NSError **)error;
- (void)send:(NSDictionary *)message;
- (void)finish;
@property (nonatomic,readonly) BOOL running;
@end
