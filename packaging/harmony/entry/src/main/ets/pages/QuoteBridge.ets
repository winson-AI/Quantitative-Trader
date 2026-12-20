import { webview } from '@kit.ArkWeb';
import { rcp } from '@kit.RemoteCommunicationKit';

export const LOCAL_PAGE: string = 'resource://rawfile/index.html';

// ArkWeb's async proxy methods are one-way. Return each response to its
// original Promise by request number, passing only a JSON-encoded string.
export const INIT_SCRIPT: string = `
(() => {
  if (window.top !== window || location.href !== 'resource://rawfile/index.html') return;
  const pending = new Map();
  let next = 0;
  function finish(id, text) {
    const job = pending.get(id);
    if (!job) return;
    pending.delete(id);
    clearTimeout(job.timer);
    if (typeof text === 'string' && text.length) job.resolve(text);
    else job.reject(new Error('行情请求失败或超时'));
  }
  Object.defineProperty(window, '__quantFlowResult', { value: finish });
  Object.defineProperty(window, 'QuantFlowQuotes', { value: Object.freeze({
    get(url) {
      return new Promise((resolve, reject) => {
        if (typeof url !== 'string' || url.length > 180 || pending.size >= 8) {
          reject(new Error('行情地址无效或并发过多'));
          return;
        }
        const id = ++next;
        const timer = setTimeout(() => finish(id, null), 13500);
        pending.set(id, {resolve, reject, timer});
        try { window.QFNative.request(id, url); } catch { finish(id, null); }
      });
    }
  }) });
})();
`;

const SHARES = /^https:\/\/web\.ifzq\.gtimg\.cn\/appstock\/app\/fqkline\/get\?param=(sh|sz)[0-9]{6},day,,,360,qfq$/;
const US = /^https:\/\/web\.ifzq\.gtimg\.cn\/appstock\/app\/usfqkline\/get\?param=us[A-Z]{1,6}\.(OQ|N|P),day,,,360,qfq$/;
const FUTURES = /^https:\/\/stock2\.finance\.sina\.com\.cn\/futures\/api\/json\.php\/InnerFuturesNewService\.getDailyKLine\?symbol=I[FHCM]0$/;
const FUND = /^https:\/\/fund\.eastmoney\.com\/pingzhongdata\/[0-9]{6}\.js$/;

function permitted(url: string): boolean {
  return typeof url === 'string' && url.length <= 180 && !/\s/.test(url) &&
    (SHARES.test(url) || US.test(url) || FUTURES.test(url) || FUND.test(url));
}

async function download(url: string): Promise<string> {
  const headers: Record<string, string> = { 'Accept': '*/*' };
  if (FUTURES.test(url)) {
    headers['Referer'] = 'https://finance.sina.com.cn/';
  }
  let session: rcp.Session | undefined;
  try {
    session = rcp.createSession({
      headers,
      requestConfiguration: {
        transfer: { autoRedirect: false, timeout: { connectMs: 4500, transferMs: 12000 } }
      }
    });
    const response = await session.get(url);
    if (response.statusCode !== 200 || !response.body || response.body.byteLength > 4194304) {
      return '';
    }
    return response.toString() ?? '';
  } catch {
    return '';
  } finally {
    session?.close();
  }
}

export class QuoteBridge {
  private controller: webview.WebviewController;
  private count: number = 0;

  constructor(controller: webview.WebviewController) {
    this.controller = controller;
  }

  private attached(): boolean {
    try {
      return this.controller.getUrl() === LOCAL_PAGE;
    } catch {
      return false;
    }
  }

  async request(id: number, url: string): Promise<void> {
    if (!Number.isSafeInteger(id) || id < 1 || !this.attached()) {
      return;
    }
    let result = '';
    if (this.count < 8 && permitted(url)) {
      this.count++;
      try {
        result = await download(url);
      } finally {
        this.count--;
      }
    }
    try {
      if (this.controller.getUrl() === LOCAL_PAGE) {
        await this.controller.runJavaScript('window.__quantFlowResult(' + id + ',' + JSON.stringify(result) + ')');
      }
    } catch {
      // The local document may have been closed while the network was idle.
    }
  }
}
