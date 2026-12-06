import { webview } from '@kit.ArkWeb';
import { promptAction } from '@kit.ArkUI';

// ImageViewer web (PWA) loaded online. Same-origin with /iv/ => no CORS issue for WebDAV Range reads.
const START_URL: string = 'https://gary-pyreader.eastasia.cloudapp.azure.com/iv/';

@Entry
@Component
struct Index {
  controller: webview.WebviewController = new webview.WebviewController();
  @State loadFailed: boolean = false;
  private lastBackTs: number = 0;

  aboutToAppear() {
    // Allow chrome://inspect debugging of the Web component (debug builds only matter).
    webview.WebviewController.setWebDebuggingAccess(true);
  }

  onBackPress(): boolean {
    if (this.controller.accessBackward()) {
      this.controller.backward();
      return true;
    }
    const now = Date.now();
    if (now - this.lastBackTs < 2000) {
      return false; // let system exit
    }
    this.lastBackTs = now;
    promptAction.showToast({ message: '再按一次退出' });
    return true;
  }

  build() {
    Stack() {
      Web({ src: START_URL, controller: this.controller })
        .javaScriptAccess(true)
        .domStorageAccess(true)   // localStorage / IndexedDB (progress, settings)
        .fileAccess(true)
        .databaseAccess(true)
        .mediaPlayGestureAccess(false) // allow video autoplay without gesture
        .overScrollMode(OverScrollMode.NEVER)
        .zoomAccess(false)
        .width('100%')
        .height('100%')
        .onErrorReceive((event) => {
          if (event && event.request.isMainFrame()) {
            this.loadFailed = true;
          }
        })
        .onPageEnd(() => {
          this.loadFailed = false;
        })

      if (this.loadFailed) {
        Column({ space: 16 }) {
          Text('无法连接服务器').fontSize(18)
          Button('重试').onClick(() => {
            this.loadFailed = false;
            this.controller.loadUrl(START_URL);
          })
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.Center)
        .backgroundColor('#FFFFFF')
      }
    }
    .width('100%')
    .height('100%')
  }
}
