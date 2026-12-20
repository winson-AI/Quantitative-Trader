#import <AppKit/AppKit.h>

// Rounded dark tile and the mint QuantFlow mark from web/public/mark.svg.
int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 2) return 1;
        NSBitmapImageRep *image = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:nil
            pixelsWide:1024 pixelsHigh:1024 bitsPerSample:8 samplesPerPixel:4 hasAlpha:YES
            isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:0 bitsPerPixel:0];
        NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithBitmapImageRep:image];
        NSBezierPath *tile = [NSBezierPath bezierPathWithRoundedRect:NSMakeRect(82,82,860,860) xRadius:196 yRadius:196];
        NSGradient *gradient = [[NSGradient alloc] initWithStartingColor:[NSColor colorWithSRGBRed:.065 green:.16 blue:.20 alpha:1]
            endingColor:[NSColor colorWithSRGBRed:.025 green:.054 blue:.093 alpha:1]];
        [gradient drawInBezierPath:tile angle:-78.];
        [[NSColor colorWithCalibratedWhite:1 alpha:.14] setStroke];
        tile.lineWidth=4;
        [tile stroke];
        NSBezierPath *ring = [NSBezierPath bezierPath];
        [ring appendBezierPathWithArcWithCenter:NSMakePoint(494,530) radius:261 startAngle:-19 endAngle:289 clockwise:NO];
        ring.lineWidth=113;
        ring.lineCapStyle=NSLineCapStyleRound;
        [[NSColor colorWithSRGBRed:.196 green:.875 blue:.71 alpha:1] setStroke];
        [ring stroke];
        NSBezierPath *line = [NSBezierPath bezierPath];
        [line moveToPoint:NSMakePoint(398,431)];
        [line lineToPoint:NSMakePoint(500,561)];
        [line lineToPoint:NSMakePoint(785,242)];
        line.lineJoinStyle=NSLineJoinStyleRound;
        line.lineCapStyle=NSLineCapStyleRound;
        line.lineWidth=92;
        [line stroke];
        NSData *png = [image representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
        return [png writeToFile:[NSString stringWithUTF8String:argv[1]] atomically:YES] ? 0 : 2;
    }
}
