#import <AppKit/AppKit.h>
#import <WebKit/WebKit.h>

// This small bridge runs on the Python main thread. The loopback ASGI
// service is already listening before the first WebKit navigation.
@interface QFDesktop : NSObject <NSApplicationDelegate, NSWindowDelegate,
                                 WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate>
@property(nonatomic, strong) NSWindow *window;
@property(nonatomic, strong) WKWebView *web;
@property(nonatomic, strong) NSURL *home;
@property(nonatomic) BOOL checking;
@property(nonatomic) int result;
@property(nonatomic) BOOL stopping;
@end

static NSMenu *menu(NSMenu *bar, NSString *name) {
    NSMenu *items = [[NSMenu alloc] initWithTitle:name];
    NSMenuItem *item = [[NSMenuItem alloc] init];
    item.submenu = items;
    [bar addItem:item];
    return items;
}

static void alert(NSString *text) {
    NSAlert *a = [[NSAlert alloc] init];
    a.messageText = @"QuantFlow";
    a.informativeText = text;
    [a addButtonWithTitle:@"好"];
    [a runModal];
}

@implementation QFDesktop

- (void)finish:(int)result {
    if (self.stopping) return;
    self.stopping = YES;
    self.result = result;
    [self.window orderOut:nil];
    [NSApp stop:nil];
    [NSApp postEvent:[NSEvent otherEventWithType:NSEventTypeApplicationDefined
        location:NSZeroPoint modifierFlags:0 timestamp:0 windowNumber:0 context:nil
        subtype:0 data1:0 data2:0] atStart:YES];
}

- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    [self finish:0];
    return NSTerminateCancel;
}

- (void)showDashboard:(id)sender {
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activate];
}

- (BOOL)applicationShouldHandleReopen:(NSApplication *)sender hasVisibleWindows:(BOOL)flag {
    [self showDashboard:nil];
    return YES;
}

- (void)showInBrowser:(id)sender {
    [[NSWorkspace sharedWorkspace] openURL:self.web.URL ?: self.home];
}

- (void)reload:(id)sender {
    [self.web reload];
}

- (void)zoomIn:(id)sender { self.web.pageZoom = MIN(2.,self.web.pageZoom+.1); }
- (void)zoomOut:(id)sender { self.web.pageZoom = MAX(.65,self.web.pageZoom-.1); }
- (void)resetZoom:(id)sender { self.web.pageZoom = 1.; }

- (void)menus {
    NSMenu *bar = [[NSMenu alloc] init];
    NSMenu *app = menu(bar,@"QuantFlow");
    [app addItemWithTitle:@"关于 QuantFlow" action:@selector(orderFrontStandardAboutPanel:) keyEquivalent:@""];
    [app addItem:[NSMenuItem separatorItem]];
    [app addItemWithTitle:@"隐藏 QuantFlow" action:@selector(hide:) keyEquivalent:@"h"];
    [app addItemWithTitle:@"退出 QuantFlow" action:@selector(terminate:) keyEquivalent:@"q"];
    NSMenu *edit = menu(bar,@"编辑");
    [edit addItemWithTitle:@"撤销" action:@selector(undo:) keyEquivalent:@"z"];
    [edit addItemWithTitle:@"重做" action:@selector(redo:) keyEquivalent:@"Z"];
    [edit addItem:[NSMenuItem separatorItem]];
    [edit addItemWithTitle:@"剪切" action:@selector(cut:) keyEquivalent:@"x"];
    [edit addItemWithTitle:@"复制" action:@selector(copy:) keyEquivalent:@"c"];
    [edit addItemWithTitle:@"粘贴" action:@selector(paste:) keyEquivalent:@"v"];
    [edit addItemWithTitle:@"全选" action:@selector(selectAll:) keyEquivalent:@"a"];
    NSMenu *view = menu(bar,@"显示");
    [view addItemWithTitle:@"重新载入" action:@selector(reload:) keyEquivalent:@"r"].target = self;
    [view addItemWithTitle:@"放大" action:@selector(zoomIn:) keyEquivalent:@"="].target = self;
    [view addItemWithTitle:@"缩小" action:@selector(zoomOut:) keyEquivalent:@"-"].target = self;
    [view addItemWithTitle:@"实际大小" action:@selector(resetZoom:) keyEquivalent:@"0"].target = self;
    [view addItem:[NSMenuItem separatorItem]];
    [view addItemWithTitle:@"在浏览器中打开" action:@selector(showInBrowser:) keyEquivalent:@"b"].target = self;
    NSMenu *windows = menu(bar,@"窗口");
    [windows addItemWithTitle:@"显示看板" action:@selector(showDashboard:) keyEquivalent:@"1"].target = self;
    [windows addItemWithTitle:@"最小化" action:@selector(performMiniaturize:) keyEquivalent:@"m"];
    [windows addItemWithTitle:@"关闭窗口" action:@selector(performClose:) keyEquivalent:@"w"];
    NSApp.mainMenu = bar;
    NSApp.windowsMenu = windows;
}

- (void)applicationDidFinishLaunching:(NSNotification *)note {
    [self menus];
    NSRect visible = NSScreen.mainScreen.visibleFrame;
    NSRect size = NSMakeRect(0,0,MIN(1440,visible.size.width*.92),MIN(940,visible.size.height*.90));
    self.window = [[NSWindow alloc] initWithContentRect:size
        styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|NSWindowStyleMaskMiniaturizable|NSWindowStyleMaskResizable
        backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"QuantFlow";
    self.window.releasedWhenClosed = NO;
    self.window.delegate = self;
    self.window.contentMinSize = NSMakeSize(760,520);
    self.window.backgroundColor = [NSColor colorWithSRGBRed:.043 green:.059 blue:.082 alpha:1];
    [self.window center];
    WKWebViewConfiguration *config = [[WKWebViewConfiguration alloc] init];
    if (self.checking) config.websiteDataStore = [WKWebsiteDataStore nonPersistentDataStore];
    self.web = [[WKWebView alloc] initWithFrame:size configuration:config];
    self.web.navigationDelegate = self;
    self.web.UIDelegate = self;
    self.web.underPageBackgroundColor = self.window.backgroundColor;
    self.web.allowsBackForwardNavigationGestures = YES;
    self.window.contentView = self.web;
    [self.web loadRequest:[NSURLRequest requestWithURL:self.home]];
    if (!self.checking) {
        [self showDashboard:nil];
    } else {
        // Same window, real API and production JS, kept off the user's screen.
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 20*NSEC_PER_SEC), dispatch_get_main_queue(), ^{
            [self finish:8];
        });
    }
}

- (void)probe {
    if (self.stopping) return;
    [self.web evaluateJavaScript:@"document.querySelectorAll('.watchItem').length > 0 && !!document.querySelector('nav a[href=\"#tuning\"]')"
        completionHandler:^(id ready, NSError *error) {
            if ([ready boolValue]) {
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2*NSEC_PER_SEC),dispatch_get_main_queue(),^{ [self finish:0]; });
            } else {
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 250*NSEC_PER_MSEC),dispatch_get_main_queue(),^{ [self probe]; });
            }
        }];
}

- (void)webView:(WKWebView *)webView didFinishNavigation:(WKNavigation *)navigation {
    if (self.checking) [self probe];
}

- (void)webViewWebContentProcessDidTerminate:(WKWebView *)webView {
    if (!self.stopping) [webView reload];
}

- (void)webView:(WKWebView *)webView decidePolicyForNavigationAction:(WKNavigationAction *)action
    decisionHandler:(void (^)(WKNavigationActionPolicy))decide {
    NSURL *url = action.request.URL;
    BOOL local = [url.scheme isEqual:@"http"] && [url.host isEqual:self.home.host] && [url.port isEqual:self.home.port];
    BOOL blob = [url.absoluteString hasPrefix:[@"blob:" stringByAppendingString:self.home.absoluteString]];
    if ((local || blob) && action.shouldPerformDownload) {
        decide(WKNavigationActionPolicyDownload);
    } else if (local) {
        decide(WKNavigationActionPolicyAllow);
    } else {
        if (!self.checking && action.navigationType == WKNavigationTypeLinkActivated &&
            ([url.scheme isEqual:@"https"] || [url.scheme isEqual:@"http"])) {
            [[NSWorkspace sharedWorkspace] openURL:url];
        }
        decide(WKNavigationActionPolicyCancel);
    }
}

- (void)webView:(WKWebView *)webView navigationAction:(WKNavigationAction *)action
    didBecomeDownload:(WKDownload *)download {
    download.delegate = self;
}

- (void)download:(WKDownload *)download decideDestinationUsingResponse:(NSURLResponse *)response
    suggestedFilename:(NSString *)name completionHandler:(void (^)(NSURL *))finish {
    NSSavePanel *panel = [NSSavePanel savePanel];
    panel.nameFieldStringValue = name.lastPathComponent;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse answer) {
        finish(answer == NSModalResponseOK ? panel.URL : nil);
    }];
}

- (void)download:(WKDownload *)download didFailWithError:(NSError *)error resumeData:(NSData *)data {
    if (error.code != NSURLErrorCancelled && !self.checking) alert(@"未能导出文件，请重试或在浏览器中打开。");
}

- (void)webView:(WKWebView *)webView runOpenPanelWithParameters:(WKOpenPanelParameters *)parameters
    initiatedByFrame:(WKFrameInfo *)frame completionHandler:(void (^)(NSArray<NSURL *> *))finish {
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.allowsMultipleSelection = parameters.allowsMultipleSelection;
    panel.canChooseDirectories = NO;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse answer) {
        finish(answer == NSModalResponseOK ? panel.URLs : nil);
    }];
}
@end

void QFError(const char *message) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        alert([NSString stringWithUTF8String:message]);
    }
}

int QFRun(const char *origin, int checking) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:checking ? NSApplicationActivationPolicyAccessory : NSApplicationActivationPolicyRegular];
        NSApp.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
        QFDesktop *desktop = [[QFDesktop alloc] init];
        desktop.home = [NSURL URLWithString:[NSString stringWithUTF8String:origin]];
        desktop.checking = checking;
        desktop.result = 9;
        NSApp.delegate = desktop;
        [NSApp run];
        desktop.web.UIDelegate = nil;
        desktop.web.navigationDelegate = nil;
        NSApp.delegate = nil;
        return desktop.result;
    }
}
