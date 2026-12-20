#import <Cocoa/Cocoa.h>

// Match --cream in the gallery, including the window's first paint.
static inline NSColor *MNCreamColor(void) {
    return [NSColor colorWithSRGBRed:250.0/255.0 green:247.0/255.0 blue:239.0/255.0 alpha:1.0];
}
