import { webview } from '@kit.ArkWeb';
import { INIT_SCRIPT, LOCAL_PAGE, QuoteBridge } from './QuoteBridge';

@Entry
@Component
struct Index {
  private controller: webview.WebviewController = new webview.WebviewController();
  private bridge: QuoteBridge = new QuoteBridge(this.controller);

  aboutToDisappear(): void {
    try {
      this.controller.deleteJavaScriptRegister('QFNative');
    } catch {
      // No registration exists when the component failed to attach.
    }
  }

  build() {
    Column() {
      Web({ src: $rawfile('index.html'), controller: this.controller })
        .javaScriptAccess(true)
        .domStorageAccess(true)
        .fileAccess(false)
        .blockNetwork(true)
        .multiWindowAccess(false)
        .javaScriptProxy({
          object: this.bridge,
          name: 'QFNative',
          methodList: [],
          asyncMethodList: ['request'],
          controller: this.controller
        })
        .javaScriptOnDocumentStart([{ script: INIT_SCRIPT, scriptRules: ['*'] }])
        .onLoadIntercept((event: OnLoadInterceptEvent) => event.data.getRequestUrl() !== LOCAL_PAGE)
        .width('100%')
        .height('100%')
    }
  }
}
