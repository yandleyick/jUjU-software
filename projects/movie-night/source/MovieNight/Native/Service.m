#import "Service.h"
#import <unistd.h>
#import <stdio.h>
@interface MNService ()
@property (nonatomic,strong) NSTask *task;
@property (nonatomic,strong) NSPipe *input;
@property (nonatomic,strong) dispatch_queue_t writes;
@end
@implementation MNService
- (BOOL)running { return self.task.running; }
- (BOOL)start:(NSError **)error {
    NSBundle *bundle=NSBundle.mainBundle;
    NSURL *helpers=[[bundle.bundleURL URLByAppendingPathComponent:@"Contents"] URLByAppendingPathComponent:@"Helpers"];
    NSURL *support=[[[NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory inDomains:NSUserDomainMask] firstObject] URLByAppendingPathComponent:@"movie night"];
    NSURL *movies=[[[NSFileManager.defaultManager URLsForDirectory:NSMoviesDirectory inDomains:NSUserDomainMask] firstObject] URLByAppendingPathComponent:@"movie night"];
    self.task=[NSTask new]; self.input=[NSPipe pipe]; NSPipe *out=[NSPipe pipe];
    self.writes=dispatch_queue_create("movie.night.service.stdin", DISPATCH_QUEUE_SERIAL);
    self.task.executableURL=[helpers URLByAppendingPathComponent:@"service/movie-night-service"];
    self.task.arguments=@[support.path,movies.path,[helpers URLByAppendingPathComponent:@"qbittorrent-nox"].path];
    self.task.standardInput=self.input; self.task.standardOutput=out;
    __weak MNService *weakSelf=self;
    if (![self.task launchAndReturnError:error]) return NO;
    int fd=dup(out.fileHandleForReading.fileDescriptor);
    [out.fileHandleForReading closeFile];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0), ^{
        FILE *stream=fdopen(fd,"r");
        if (stream) {
            char *line=NULL; size_t capacity=0; ssize_t count;
            while ((count=getline(&line,&capacity,stream))>=0) { @autoreleasepool {
                if (count>48000000) continue;
                NSData *data=[NSData dataWithBytes:line length:(NSUInteger)count];
                id msg=[NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
                if ([msg isKindOfClass:NSDictionary.class]) dispatch_async(dispatch_get_main_queue(), ^{ if (weakSelf.receive) weakSelf.receive(msg); });
            }}
            free(line); fclose(stream);
        } else if (fd>=0) close(fd);
        dispatch_async(dispatch_get_main_queue(), ^{ if (weakSelf.ended) weakSelf.ended(); });
    });
    return YES;
}
- (void)send:(NSDictionary *)message {
    if (!self.running) return;
    dispatch_async(self.writes,^{
        @autoreleasepool {
            NSMutableData *data=[[NSJSONSerialization dataWithJSONObject:message options:0 error:nil] mutableCopy];
            if (!data) return;
            [data appendBytes:"\n" length:1];
            [self.input.fileHandleForWriting writeData:data error:nil];
        }
    });
}
- (void)finish {
    [self send:@{@"id":@"stop", @"method":@"shutdown"}];
    if (self.writes) dispatch_async(self.writes, ^{ [self.input.fileHandleForWriting closeAndReturnError:nil]; });
}
@end
