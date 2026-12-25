// ============================================================
// SmartGlass HUD v0.5.0 (GC9107版) — BLE MVP prototype
// v0.5.0: Wi-Fi is opt-in. UDP discovery and HMAC challenge-response
// enable a plaintext, display-only TCP link. Provision via BLE or USB.
#ifndef SGH_WIFI_LINK
#define SGH_WIFI_LINK 0
#endif

// v0.4.0: 日本語表示対応。認証済み状態のメッセージ表示を専用レンダラに
//   差し替え、M PLUS 1 Regular (OFL) から生成した 16px ビットマップ
//   フォント (font_jp.h: 全角5559字/半角114字) で UTF-8 テキストを
//   最大4行・ピクセル幅折り返しで描く。TXT: は UTF-8 のまま最大
//   200バイト保持する。その他の状態 (ペアリング/QR/WAIT/LOCKED) と
//   コマンド体系・BOOTボタン・シリアルは v0.3.4 と同一。
//   フォント生成: tools/gen_font_jp.py / 詳細: V04_NOTES.md
//
// v0.3.4: 上下 (回転) 調整を追加。左眼用試作品に合わせ、プリズム越しの見た目で
//   「左が上・右が下」になる回転をデフォルトにした。
//   回転は ROT:0..3 (パネル側: 0=なし / 1=時計回り / 2=180° / 3=反時計回り) で
//   反転と独立に設定でき、MADCTL表で合成する。プリズム越しの見た目は鏡像合成で
//   回転方向が逆になるため、見た目時計回り = パネル側 ROT:3 (MADCTL MVのみ 0x28)。
//   設定経路: BLE ROT:n (未認証可) / USBシリアル ROT:n・ROT:CYCLE /
//   BOOTダブルタップ (短押し2回で回転を90°進める。反転トグルは2回で相殺される)。
//   回転は NVS に保存。MV使用時はドライバ側で表示オフセットも入れ替える。
//
// v0.3.3: 単眼プリズム試作品向けに「文字が読める」ことを最優先に改良。
//  6. 左右反転 (MIR) のデフォルトを ON に変更。プリズム/反射板越しで
//     そのまま文字が読める状態で起動する (NVSに保存済みの設定があればそれを優先)。
//  7. BOOTボタンの短押し (離した時に 80ms〜2秒) で反転をその場でトグル。
//     BLEも認証も不要。直接画面でQRを読みたい時は短押しで反転OFFに戻せる。
//     5秒長押しのペアリングリセットは従来通り。
//  8. MIR:0 / MIR:1 を未認証・未ペアリングでも受け付けるように変更
//     (表示の向きは機密ではない。ペアリングコードを読む前に反転できる必要があるため)。
//  9. USBシリアル (115200) からも MIR:0 / MIR:1 / MIR:TOGGLE / CODE / STATUS を
//    受け付ける。host PC経由で表示が読めなくてもコード確認と反転設定ができる。
// 10. ペアリング画面: 反転ON (プリズム使用中) の時はQRを出さずコード画面のみ表示
//     (鏡像QRは直接スキャンできず、トンネル越しスキャンも実用的でないため)。
//     コードはプリズム越しに読んでスマホへ手入力する。反転OFF時は従来通り
//     コード画面とQR画面を4秒交互表示。
//
// v0.3.2: ペアリング画面にQRコード表示を追加 (コード画面と4秒交互)。
//   QRペイロード: sghud://pair?c=<6桁コード>&n=SG-HUD-01
//   iPhone標準カメラでも読める (アプリ側スキャナはIPAフェーズで追加)。
//   QR生成は ricmoo/QRCode (MIT, qrcode.c/h同梱)。Version 4 / ECC LOW。
//
// v0.3スターターキットからの変更点:
//  1. LCDドライバを Arduino_GFX の ST7789 から、SpotPear公式デモの
//     初期化シーケンスをそのまま使う自前 GC9107 ドライバ (lcd_gc9107.cpp)
//     に差し替え。ピンは MOSI39/SCLK40/CS41/DC42/RST38/BL14、offset(2,1)。
//     ※ Arduino_GFX にも GC9107 クラスはあるが初期化列が汎用品で
//       メーカー実績列と異なるため、実績列 verbatim のこちらを採用。
//  2. 描画は 128x128 RGB565 フレームバッファ + 5x7フォント (font5x7.h)。
//     Arduino_GFX_Library への依存を廃止。
//  3. Core 3.0.3 の接続 ID 付き BLE コールバックを使用。
//  4. MIR:0 / MIR:1 コマンド追加 (要認証)。プリズム/反射板越しに読む時は
//     MIR:1 で左右反転を NVS に保存し、次回起動時から適用する。
//  5. 画面再描画は内容が変わった時だけ (ちらつき軽減)。
//
// GATT / コマンド体系は v0.3 の iOS アプリと互換 (UUID・コマンド不変)。
// セキュリティ上の注意は v0.3 から不変: 6桁コードはアプリ層の簡易認証で
// BLE Secure Connections ではない。信頼できる環境でのみ使うこと。
// ============================================================
#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>
#include <Preferences.h>
#include <mutex>
#include <esp_gatts_api.h>
#if SGH_WIFI_LINK
#include <mbedtls/md.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#endif
#include <esp_system.h>
#include "lcd_gc9107.h"
#include "font5x7.h"
#include "font_jp.h"
#include "qrcode.h"

static const char* SERVICE_UUID = "ac410000-7a01-4b0a-9a9f-8c2a013a0001";
static const char* WRITE_UUID   = "ac410001-7a01-4b0a-9a9f-8c2a013a0001";
static const char* STATUS_UUID  = "ac410002-7a01-4b0a-9a9f-8c2a013a0001";

// ---- 色 (RGB565) ----
static constexpr uint16_t COL_BLACK = 0x0000;
static constexpr uint16_t COL_WHITE = 0xFFFF;
static constexpr uint16_t COL_CYAN  = 0x07FF;
static constexpr uint16_t COL_BLUE  = 0x001F;
static constexpr uint16_t COL_GREEN = 0x07E0;

// ---- フレームバッファ (RGB565 ビッグエンディアンで保持し、そのまま流す) ----
static uint8_t fb[LCD_W * LCD_H * 2];
static bool fbDirty = true;

static void fbPixel(int x, int y, uint16_t color) {
  if (x < 0 || x >= LCD_W || y < 0 || y >= LCD_H) return;
  size_t i = ((size_t)y * LCD_W + x) * 2;
  fb[i] = color >> 8;
  fb[i + 1] = color & 0xFF;
}
static void fbClear(uint16_t color) {
  for (int i = 0; i < LCD_W * LCD_H; i++) {
    fb[i * 2] = color >> 8;
    fb[i * 2 + 1] = color & 0xFF;
  }
}
static void fbHLine(int x, int y, int w, uint16_t color) {
  for (int i = 0; i < w; i++) fbPixel(x + i, y, color);
}
// 5x7フォント描画。scale倍、文字セルは 6*scale × 8*scale。
static void fbChar(int x, int y, char c, uint16_t color, int scale) {
  unsigned char uc = (unsigned char)c;
  for (int col = 0; col < 5; col++) {
    uint8_t bits = pgm_read_byte(&FONT5X7[uc * 5 + col]);
    for (int row = 0; row < 7; row++) {
      if (bits & (1 << row)) {
        for (int dx = 0; dx < scale; dx++)
          for (int dy = 0; dy < scale; dy++)
            fbPixel(x + col * scale + dx, y + row * scale + dy, color);
      }
    }
  }
}
static void fbText(int x, int y, const String& s, uint16_t color, int scale) {
  int cx = x;
  for (size_t i = 0; i < s.length(); i++) {
    fbChar(cx, y, s[i], color, scale);
    cx += 6 * scale;
    if (cx + 6 * scale > LCD_W) break;
  }
}
static void fbFlush() {
  lcdDrawBlock(0, 0, LCD_W, LCD_H, fb, sizeof(fb));
  fbDirty = false;
}

// ---- 状態 ----
std::mutex stateMutex;
esp_gatt_if_t hudInterface = ESP_GATT_IF_NONE;
uint16_t activePeer = 0xffff;
Preferences prefs;
BLEServer* server = nullptr;
BLECharacteristic* statusChar = nullptr;
bool connected = false, authorized = false, paired = false;
uint32_t pairingCode = 0;
String savedToken, currentText = "READY";
String pendingText = "";
bool pending = false;
bool mirrorMode = false;
uint8_t rotMode = 3;  // v0.3.4: パネル側回転 (既定3 = プリズム越しで左が上になる向き)

Preferences wifiPrefs;
String wifiSsid = "", wifiPass = "";
bool tcpAuthed = false;
String serialLine;
#if SGH_WIFI_LINK
static const uint16_t DISCOVERY_PORT = 8767;
String tcpNonce;
unsigned long challengeStart;
WiFiUDP udp;
WiFiClient tcpClient;
bool udpStarted = false;
bool tcpWasUp = false;         // 切断検出用に前回の接続状態を保持
bool wifiJoining = false;      // WiFi.begin 済みで接続待ち
unsigned long wifiNextTryMs = 0;    // 次に begin / 再試行してよい時刻
unsigned long wifiBackoffMs = 5000; // 再接続バックオフ (5s→10s→…→60s)
unsigned long lastDiscoverMs = 0;   // 最後に探索ブロードキャストした時刻
String tcpRxBuf = "";               // TCP 行組み立てバッファ

bool wifiOnline() { return WiFi.status() == WL_CONNECTED; }

#else
bool wifiOnline() { return false; }
#endif

void closeDisplayLink() {
  tcpAuthed = false;
#if SGH_WIFI_LINK
  tcpClient.stop();
  tcpWasUp = false;
  tcpRxBuf = "";
  tcpNonce = "";
  fbDirty = true;
#endif
}

// "WIFISET:<ssid>\t<password>" の解析。成功したら true。
bool parseWifiSet(const String& v, String& ssid, String& pass) {
  if (!v.startsWith("WIFISET:")) return false;
  String rest = v.substring(8);
  int tab = rest.indexOf('\t');
  if (tab < 0) return false;
  ssid = rest.substring(0, tab);
  pass = rest.substring(tab + 1);
  return ssid.length() > 0;
}

// 認証情報を保存し、新しい設定でつなぎ直す (状態機械が次回 loop で begin)。
// 呼び出し側はこの前に WIFI_OK を返しておくこと (リンクが落ちるため)。
void wifiApplyCredentials(const String& ssid, const String& pass) {
  wifiSsid = ssid;
  wifiPass = pass;
  wifiPrefs.putString("ssid", ssid);
  wifiPrefs.putString("pass", pass);
  closeDisplayLink();
#if SGH_WIFI_LINK
  WiFi.disconnect();
  wifiJoining = false;
  wifiBackoffMs = 5000;
  wifiNextTryMs = 0;
#endif
}

// 認証情報を消去し、Wi-Fi を切る。
void wifiForget() {
  wifiPrefs.remove("ssid");
  wifiPrefs.remove("pass");
  wifiSsid = "";
  wifiPass = "";
  closeDisplayLink();
#if SGH_WIFI_LINK
  WiFi.disconnect(true, true);
  wifiJoining = false;
#endif
}

void showLines(const String& top, const String& middle, const String& bottom) {
  fbClear(COL_BLACK);
  fbText(6, 8, top, COL_CYAN, 1);
  fbHLine(6, 23, 116, COL_BLUE);
  fbText(6, 43, middle.substring(0, 9), COL_WHITE, 2);
  fbText(6, 107, bottom.substring(0, 19), COL_GREEN, 1);
  fbDirty = true;
}

// ---- v0.4.0: 日本語メッセージ表示 (認証済み・接続状態専用) ----
// UTF-8 デコーダ。不正バイトは U+FFFD として1バイト進める。
static uint32_t utf8Next(const char*& p) {
  unsigned char c = (unsigned char)*p;
  if (c == 0) return 0;
  if (c < 0x80) { p++; return c; }
  int n; uint32_t cp;
  if ((c & 0xE0) == 0xC0)      { n = 1; cp = c & 0x1F; }
  else if ((c & 0xF0) == 0xE0) { n = 2; cp = c & 0x0F; }
  else if ((c & 0xF8) == 0xF0) { n = 3; cp = c & 0x07; }
  else { p++; return 0xFFFD; }
  for (int i = 0; i < n; i++) {
    unsigned char cc = (unsigned char)p[1];
    if ((cc & 0xC0) != 0x80) { p++; return 0xFFFD; }
    cp = (cp << 6) | (cc & 0x3F);
    p++;
  }
  p++;
  return cp;
}
// フォント検索 (二分探索)。見つかればビットマップ先頭と字幅 (16 or 8) を返す。
static const uint8_t* jpGlyph(uint32_t cp, int* width) {
  if (cp > 0xFFFF) return nullptr;
  int lo = 0, hi = FONT_JP_FULL_COUNT - 1;
  while (lo <= hi) {
    int mid = (lo + hi) >> 1;
    uint16_t v = pgm_read_word(&FONT_JP_FULL_CP[mid]);
    if (v == cp) { *width = 16; return &FONT_JP_FULL_BITS[(size_t)mid * 32]; }
    if (v < cp) lo = mid + 1; else hi = mid - 1;
  }
  lo = 0; hi = FONT_JP_HALF_COUNT - 1;
  while (lo <= hi) {
    int mid = (lo + hi) >> 1;
    uint16_t v = pgm_read_word(&FONT_JP_HALF_CP[mid]);
    if (v == cp) { *width = 8; return &FONT_JP_HALF_BITS[(size_t)mid * 16]; }
    if (v < cp) lo = mid + 1; else hi = mid - 1;
  }
  return nullptr;
}
static void fbGlyphJp(int x, int y, const uint8_t* bits, int w, uint16_t color) {
  int bpr = w / 8;
  for (int r = 0; r < 16; r++) {
    for (int b = 0; b < bpr; b++) {
      uint8_t v = pgm_read_byte(bits + r * bpr + b);
      for (int bit = 0; bit < 8; bit++)
        if (v & (0x80 >> bit)) fbPixel(x + b * 8 + bit, y + r, color);
    }
  }
}
// 未収録字形用の枠 (豆腐)
static void fbBox(int x, int y, int w, uint16_t color) {
  for (int i = 0; i < w; i++) { fbPixel(x + i, y + 2, color); fbPixel(x + i, y + 13, color); }
  for (int j = 2; j <= 13; j++) { fbPixel(x, y + j, color); fbPixel(x + w - 1, y + j, color); }
}
// 上段 "SMARTGLASS" と下段ステータス行は showLines と同一レイアウト。
// メッセージ領域 y=28..100 に 16px 行高・行ピッチ 18px で最大4行、
// ピクセル幅 (全角16/ASCII12) で折り返す。'\n' は明示改行。
void showMessage(const String& msg, const String& bottom) {
  fbClear(COL_BLACK);
  fbText(6, 8, "SMARTGLASS", COL_CYAN, 1);
  fbHLine(6, 23, 116, COL_BLUE);
  const int X0 = 0, Y0 = 28, PITCH = 18, MAXW = 128, MAXLINES = 4;
  int x = X0, line = 0;
  const char* p = msg.c_str();
  while (*p && line < MAXLINES) {
    if (*p == '\n') { p++; line++; x = X0; continue; }
    if (*p == '\r') { p++; continue; }
    uint32_t cp = utf8Next(p);
    if (cp < 0x20) continue;  // その他の制御文字は幅0で無視
    int w = 12;
    const uint8_t* g = nullptr;
    if (cp >= 0x80) {
      g = jpGlyph(cp, &w);
      if (!g) w = 16;  // 未収録: 幅だけ確保して箱で描く
    }
    // ASCII (cp < 0x80) は jpGlyph を使わず、下の分岐で 5x7 を2倍 (10x14)
    // で描く。M+半角の圧縮字形は 'M' 等が潰れて読めないため (送り幅12px)。
    if (x + w > X0 + MAXW) {
      line++; x = X0;
      if (line >= MAXLINES) break;  // 4行を超える分は切り捨て
    }
    int y = Y0 + line * PITCH;
    if (g) fbGlyphJp(x, y, g, w, COL_WHITE);
    else if (cp < 0x7F) fbChar(x, y + 1, (char)cp, COL_WHITE, 2);  // ASCII予備: 5x7 を2倍 (10x14)
    else fbBox(x, y, w, COL_WHITE);
    x += w;
  }
  fbText(6, 107, bottom.substring(0, 19), COL_GREEN, 1);
  fbDirty = true;
}
// ---- ペアリング用QR (Version 4 = 33x33モジュール, ECC LOW) ----
static QRCode qrObj;
static uint8_t qrBuf[256];
static bool qrReady = false;
void genQR() {
  char payload[48];
  snprintf(payload, sizeof(payload), "sghud://pair?c=%06lu&n=SG-HUD-01", (unsigned long)pairingCode);
  qrReady = (qrcode_initText(&qrObj, qrBuf, 4, ECC_LOW, payload) == 0);
}
void showQR() {
  fbClear(COL_WHITE);
  if (qrReady) {
    const int scale = 3;
    int off = (LCD_W - qrObj.size * scale) / 2;  // 白マージン込みで中央配置
    for (int y = 0; y < qrObj.size; y++)
      for (int x = 0; x < qrObj.size; x++)
        if (qrcode_getModule(&qrObj, x, y))
          for (int dx = 0; dx < scale; dx++)
            for (int dy = 0; dy < scale; dy++)
              fbPixel(off + x * scale + dx, off + y * scale + dy, COL_BLACK);
  }
  fbDirty = true;
}

void status(const String& s) {
  if (statusChar) { statusChar->setValue(s.c_str()); if (connected) statusChar->notify(); }
  Serial.println(s);
}
// 反転×回転 → MADCTL 合成表 (BGRビットはドライバ側で付与するので含めない)
// rot: 0=なし / 1=パネル時計回り / 2=180° / 3=パネル反時計回り
static const uint8_t MADCTL_TABLE[2][4] = {
  {0x00, 0x60, 0xC0, 0xA0},  // mirror OFF
  {0x40, 0xE0, 0x80, 0x20},  // mirror ON (rot3 = MVのみ: プリズム越しで左が上・右が下)
};
void applyOrientation() {
  lcdSetOrientation(MADCTL_TABLE[mirrorMode ? 1 : 0][rotMode & 3]);
  fbDirty = true;
}
void applyRotation(uint8_t r, bool save) {
  rotMode = r & 3;
  if (save) prefs.putUChar("rot", rotMode);
  applyOrientation();
  Serial.printf("ROT:%u (madctl=0x%02X)\n", rotMode, MADCTL_TABLE[mirrorMode ? 1 : 0][rotMode] | 0x08);
}
// 左右反転の適用 (NVS保存つき)。BLE / シリアル / BOOTボタン共通。
void applyMirror(bool on, bool save) {
  mirrorMode = on;
  if (save) prefs.putBool("mirror", on);
  applyOrientation();
  Serial.println(on ? "MIRROR:ON (prism)" : "MIRROR:OFF (direct)");
}
String makeToken() {
  char b[33]; for (int i = 0; i < 32; i++) b[i] = "0123456789abcdef"[esp_random() % 16]; b[32] = 0;
  return String(b);
}
void resetPairing() {
  prefs.remove("token"); savedToken = ""; paired = false; authorized = false;
  closeDisplayLink();
  currentText = pendingText = serialLine = "";
  pending = false;
  fbClear(COL_BLACK);
  fbDirty = true;
  statusChar->setValue("");
  pairingCode = 100000 + (esp_random() % 900000);
  genQR();
  status("PAIR_RESET");
}

// Record the interface for a connection-scoped notification. The normal
// characteristic notify() fans out to all peers, so never use it for TOKEN.
void captureInterface(esp_gatts_cb_event_t event, esp_gatt_if_t iface,
                      esp_ble_gatts_cb_param_t* param) {
  if (event == ESP_GATTS_REG_EVT && param->reg.status == ESP_GATT_OK)
    hudInterface = iface;
}

class ServerCallbacks : public BLEServerCallbacks {
  void onConnect(BLEServer* s, esp_ble_gatts_cb_param_t* param) override {
    std::lock_guard<std::mutex> lock(stateMutex);
    if (connected) { s->disconnect(param->connect.conn_id); return; }
    activePeer = param->connect.conn_id;
    connected = true; authorized = false; fbDirty = true;
  }
  void onDisconnect(BLEServer* s, esp_ble_gatts_cb_param_t* param) override {
    std::lock_guard<std::mutex> lock(stateMutex);
    if (param->disconnect.conn_id != activePeer) return;
    activePeer = 0xffff;
    connected = false; authorized = false; fbDirty = true;
    statusChar->setValue("");
    BLEDevice::startAdvertising();
  }
};
class WriteCallbacks : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic* c, esp_ble_gatts_cb_param_t* param) override {
    std::lock_guard<std::mutex> lock(stateMutex);
    String v(c->getValue().c_str());
    c->setValue("");
    if (!connected || !param || param->write.conn_id != activePeer) return;
    if (v == "MIR:0" || v == "MIR:1") {
      // v0.3.3: 反転は未認証でも可 (コードを読む前に向きを直す必要があるため)
      applyMirror(v == "MIR:1", true);
      status(mirrorMode ? "MIR_OK:1" : "MIR_OK:0");
    } else if (v.startsWith("ROT:") && v.length() == 5 && v[4] >= '0' && v[4] <= '3') {
      // v0.3.4: 回転も未認証でも可 (向き合わせはペアリング前に必要)
      applyRotation(v[4] - '0', true);
      status("ROT_OK:" + String(rotMode));
    } else if (v.startsWith("PAIR:") && !paired) {
      if (v == "PAIR:" + String(pairingCode) && hudInterface != ESP_GATT_IF_NONE) {
        String token = makeToken();
        String reply = "TOKEN:" + token;
        if (prefs.putString("token", token) != token.length() ||
            esp_ble_gatts_send_indicate(hudInterface, activePeer, statusChar->getHandle(),
                reply.length(), (uint8_t*)reply.c_str(), false) != ESP_OK) {
          prefs.remove("token");
          status("ERR:PAIR");
          return;
        }
        savedToken = token;
        paired = true; authorized = true;
        statusChar->setValue("");
      } else status("ERR:CODE");
    } else if (v.startsWith("AUTH:") && paired) {
      authorized = (v.substring(5) == savedToken);
      status(authorized ? "AUTH_OK" : "ERR:AUTH");
    } else if (v == "PING") {
      status(authorized ? "PONG" : "ERR:AUTH");
    } else if (v.startsWith("TXT:") && authorized) {
      // v0.4.0: UTF-8 のまま最大200バイト保持し、複数行レンダラで表示する。
      // (200バイト境界で UTF-8 シーケンスが割れた場合は末尾が豆腐になる)
      String t = v.substring(4);
      if (t.length() > 200) t = t.substring(0, 200);
      pendingText = t; pending = true; status("TXT_OK");
    } else if (v.startsWith("WIFISET:") && authorized) {
      // v0.5.0: Wi-Fi認証情報の設定 (認証済みBLEのみ)。先に WIFI_OK を
      // 返してから適用する (適用でWi-Fiリンクが落ちるため)。
      String ssid, pass;
      if (parseWifiSet(v, ssid, pass)) { status("WIFI_OK"); wifiApplyCredentials(ssid, pass); }
      else status("ERR:FORMAT");
    } else if (v == "WIFIFORGET" && authorized) {
      status("WIFI_OK"); wifiForget();
    } else if (v == "UNPAIR" && authorized) {
      resetPairing();
    } else status("ERR:UNAUTHORIZED");
    fbDirty = true;
  }
};

void setup() {
  Serial.begin(115200);
  pinMode(0, INPUT_PULLUP);
  prefs.begin("smartglass", false);
  wifiPrefs.begin("wificfg", false);
  wifiSsid = wifiPrefs.getString("ssid", "");
  wifiPass = wifiPrefs.getString("pass", "");
#if SGH_WIFI_LINK
  WiFi.persistent(false);
  WiFi.setAutoReconnect(false);
#endif
  savedToken = prefs.getString("token", "");
  paired = savedToken.length() == 32;
  mirrorMode = prefs.getBool("mirror", true);  // v0.3.3: 既定ON (プリズム越しで読める向き)
  rotMode = prefs.getUChar("rot", 3);          // v0.3.4: 既定3 (左眼用: プリズム越しで左が上・右が下)
  pairingCode = 100000 + (esp_random() % 900000);
  genQR();

  lcdInit();                       // GC9107 + メーカー初期化列、BL 100%
  lcdSetBacklight(80);             // HUD用途に少し落とす
  applyOrientation();              // 反転×回転を MADCTL に反映

  BLEDevice::init("SG-HUD-01");
  BLEDevice::setCustomGattsHandler(captureInterface);
  server = BLEDevice::createServer();
  server->setCallbacks(new ServerCallbacks());
  BLEService* service = server->createService(SERVICE_UUID);
  BLECharacteristic* rx = service->createCharacteristic(WRITE_UUID, BLECharacteristic::PROPERTY_WRITE);
  rx->setCallbacks(new WriteCallbacks());
  statusChar = service->createCharacteristic(STATUS_UUID,
      BLECharacteristic::PROPERTY_READ | BLECharacteristic::PROPERTY_NOTIFY);
  statusChar->addDescriptor(new BLE2902());
  statusChar->setValue("READY");
  service->start();
  BLEAdvertising* advertising = BLEDevice::getAdvertising();
  advertising->addServiceUUID(SERVICE_UUID);
  advertising->setScanResponse(true);
  BLEDevice::startAdvertising();
  Serial.println("SmartGlass HUD v0.5.0 (GC9107+MIR+ROT+JP+WIFI) advertising as SG-HUD-01");
  Serial.println(mirrorMode ? "MIRROR:ON (prism)" : "MIRROR:OFF (direct)");
  Serial.printf("ROT:%u (madctl=0x%02X)\n", rotMode, MADCTL_TABLE[mirrorMode ? 1 : 0][rotMode] | 0x08);
  Serial.println(SGH_WIFI_LINK ? "WIFI: enabled" : "WIFI: disabled");
  Serial.println("Serial cmds: MIR:1 / MIR:0 / MIR:TOGGLE / ROT:0-3 / ROT:CYCLE / CODE / STATUS / WIFISET:ssid<TAB>pass / WIFIFORGET");
}

// ---- USBシリアルコマンド (host PCから表示なしで操作・確認するため) ----
void handleSerial() {
  String& line = serialLine;
  while (Serial.available()) {
    char ch = (char)Serial.read();
    if (ch == '\n' || ch == '\r') {
      line.trim();
      if (line == "MIR:1") { applyMirror(true, true); Serial.println("MIR_OK:1"); }
      else if (line == "MIR:0") { applyMirror(false, true); Serial.println("MIR_OK:0"); }
      else if (line == "MIR:TOGGLE") { applyMirror(!mirrorMode, true); Serial.println(mirrorMode ? "MIR_OK:1" : "MIR_OK:0"); }
      else if (line.startsWith("ROT:") && line.length() == 5 && line[4] >= '0' && line[4] <= '3') {
        applyRotation(line[4] - '0', true); Serial.printf("ROT_OK:%u\n", rotMode);
      }
      else if (line == "ROT:CYCLE") { applyRotation((rotMode + 1) & 3, true); Serial.printf("ROT_OK:%u\n", rotMode); }
      else if (line.startsWith("WIFISET:")) {
        String ssid, pass;
        if (parseWifiSet(line, ssid, pass)) { wifiApplyCredentials(ssid, pass); Serial.println("WIFI_OK"); }
        else Serial.println("ERR:FORMAT");
      }
      else if (line == "WIFIFORGET") { wifiForget(); Serial.println("WIFI_OK"); }
      else if (line == "CODE") { Serial.printf("CODE:%06lu\n", (unsigned long)pairingCode); }
      else if (line == "STATUS") {
        bool w = wifiOnline();
        String ip = "-";
#if SGH_WIFI_LINK
        if (w) ip = WiFi.localIP().toString();
#endif
        Serial.printf("STATUS v0.5.0 paired=%d connected=%d authorized=%d mirror=%d rot=%u code=%06lu wifi=%d ip=%s id=SG-HUD\n",
                      paired ? 1 : 0, connected ? 1 : 0, authorized ? 1 : 0, mirrorMode ? 1 : 0,
                      rotMode, (unsigned long)pairingCode, w ? 1 : 0, ip.c_str());
      }
      line = "";
    } else if (line.length() < 160) {  // WIFISET (ssid+TAB+pass) が入る長さ
      line += ch;
    }
  }
}

#if SGH_WIFI_LINK
String linkMac(const String& message) {
  uint8_t digest[32];
  const auto* md = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
  if (!md || mbedtls_md_hmac(md, (const uint8_t*)savedToken.c_str(), savedToken.length(),
          (const uint8_t*)message.c_str(), message.length(), digest)) return "";
  char hex[65];
  for (int i = 0; i < 32; ++i) snprintf(hex + 2*i, 3, "%02x", digest[i]);
  return String(hex);
}

bool verifyHost(const String& line) {
  if (!paired || tcpNonce.length() != 32 || !line.startsWith("PROOF:") ||
      line.length() != 103 || line[70] != ':') return false;
  String expected = linkMac(tcpNonce);
  if (expected.length() != 64) return false;
  volatile uint8_t diff = 0;
  for (int i = 0; i < 64; ++i) diff |= expected[i] ^ line[6+i];
  if (diff) return false;
  String proof = linkMac("HUD:" + tcpNonce + line.substring(71));
  if (proof.length() != 64) return false;
  tcpClient.println("HUD:" + proof);
  tcpNonce = "";
  return true;
}

// No command dispatcher on this transport, even for authenticated peers.
void handleTcpLine(const String& line) {
  if (!tcpAuthed) {
    if (!verifyHost(line)) { closeDisplayLink(); return; }
    tcpAuthed = true;
    fbDirty = true;
    return;
  }
  if (!line.startsWith("TXT:") || line.length() > 204) return;
  String text = line.substring(4);
  String prefix = text;
  prefix.trim();
  prefix.toUpperCase();
  for (const char* verb : {"WIFI", "UNPAIR", "PAIR", "AUTH", "TOKEN:", "MIR:",
                           "ROT:", "PING", "STATUS", "CODE", "TXT:", "PROOF:", "NONCE:"})
    if (prefix.startsWith(verb)) return;
  pendingText = text;
  pending = true;
}

// ---- v0.5.0: Wi-Fi 状態機械 (非ブロッキング) ----
// 状態遷移: 未設定なら何もしない → begin → 接続待ち (15秒で打ち切り、
// バックオフして再試行) → オンライン: UDP探索/TCP維持。TCP が切れたら
// 探索に戻る。Wi-Fi が落ちたら TCP/UDP を畳んで join からやり直す。
void wifiLoop() {
  if (!paired) return;
  unsigned long now = millis();

  if (!wifiOnline()) {
    if (tcpWasUp) closeDisplayLink();
    if (udpStarted) { udp.stop(); udpStarted = false; }
    if (wifiSsid.length() == 0) { wifiJoining = false; return; }
    if (!wifiJoining && (long)(now - wifiNextTryMs) >= 0) {
      WiFi.mode(WIFI_STA);
      WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
      wifiJoining = true;
      wifiNextTryMs = now + 15000;  // この間に繋がらなければ再試行
      Serial.println("WIFI: joining");
    } else if (wifiJoining && (long)(now - wifiNextTryMs) >= 0) {
      WiFi.disconnect();
      wifiJoining = false;
      wifiNextTryMs = now + wifiBackoffMs;
      wifiBackoffMs = (wifiBackoffMs * 2 > 60000) ? 60000 : wifiBackoffMs * 2;
      Serial.println("WIFI: join timeout, backing off");
    }
    return;
  }

  // オンライン
  if (wifiJoining) {
    wifiJoining = false;
    wifiBackoffMs = 5000;
    Serial.println("WIFI: online ip=" + WiFi.localIP().toString());
  }
  if (!udpStarted) { udp.begin(DISCOVERY_PORT); udpStarted = true; }

  if (tcpClient.connected()) {
    if (!tcpAuthed && now - challengeStart > 10000) { closeDisplayLink(); return; }
    for (int i = 0; i < 512 && tcpClient.available(); ++i) {
      int ch = tcpClient.read();
      if (ch == '\n') {
        String line = tcpRxBuf;
        tcpRxBuf = "";
        handleTcpLine(line);
        if (!tcpWasUp) return;
      } else if (ch < 32 || tcpRxBuf.length() >= 204) {
        closeDisplayLink();
        return;
      } else tcpRxBuf += (char)ch;
    }
    return;
  }
  if (tcpWasUp) closeDisplayLink();

  // 探索: 5秒ごとにブロードキャストし、サーバ応答を待つ
  if (now - lastDiscoverMs >= 5000) {
    lastDiscoverMs = now;
    udp.beginPacket(IPAddress(255, 255, 255, 255), DISCOVERY_PORT);
    udp.print("SGHUD_DISCOVER");
    udp.endPacket();
  }
  int sz = udp.parsePacket();
  if (sz > 0) {
    char buf[96];
    int n = udp.read(buf, sizeof(buf) - 1);
    if (n > 0) {
      buf[n] = 0;
      String msg(buf);
      msg.trim();
      if (msg == "SGHUD_SERVER 8766" && tcpClient.connect(udp.remoteIP(), 8766)) {
        tcpWasUp = true;
        tcpAuthed = false;
        tcpRxBuf = "";
        tcpNonce = makeToken();
        challengeStart = millis();
        tcpClient.println("NONCE:" + tcpNonce);
        fbDirty = true;
      }
    }
  }
}
#endif

void updateHud() {
  std::lock_guard<std::mutex> lock(stateMutex);
  handleSerial();
#if SGH_WIFI_LINK
  wifiLoop();
#endif

  // BOOTボタン: 短押し (離した時 80ms〜2秒) = 左右反転トグル / 5秒長押し = ペアリング消去
  static unsigned long pressStart = 0;
  static bool pressing = false;
  static bool resetDone = false;
  static unsigned long lastTapMs = 0;
  bool btnLow = (digitalRead(0) == LOW);
  unsigned long nowMs = millis();
  if (btnLow && !pressing) {
    pressing = true; pressStart = nowMs; resetDone = false;
  } else if (btnLow && pressing && !resetDone && nowMs - pressStart > 5000) {
    resetPairing(); resetDone = true; fbDirty = true;
  } else if (!btnLow && pressing) {
    unsigned long dur = nowMs - pressStart;
    pressing = false;
    if (!resetDone && dur >= 80 && dur < 2000) {
      applyMirror(!mirrorMode, true);
      status(mirrorMode ? "MIR_OK:1" : "MIR_OK:0");
      // v0.3.4: ダブルタップ (900ms以内に2回目) で回転を90°進める (反転は2回で相殺)
      if (nowMs - lastTapMs < 900) {
        applyRotation((rotMode + 1) & 3, true);
        status("ROT_OK:" + String(rotMode));
      }
      lastTapMs = nowMs;
    }
    resetDone = false;
  }

  if (pending) { currentText = pendingText; pending = false; fbDirty = true; }

  if (!paired) {
    if (mirrorMode) {
      // プリズム使用中: コード画面のみ (プリズム越しに読んで手入力)。QRは出さない。
      if (fbDirty) {
        showLines("PAIR READY", String(pairingCode), "PRISM MODE TAP=QR");
        fbFlush();
      }
    } else {
      // 直接表示: コード画面とQR画面を4秒ごとに交互表示
      static int lastPhase = -1;
      int phase = (millis() / 4000) % 2;
      if (phase != lastPhase || fbDirty) {
        if (phase == 0) showLines("PAIR READY", String(pairingCode), "SCAN QR ->");
        else showQR();
        fbFlush();
        lastPhase = phase;
      }
    }
  } else if (fbDirty) {
    // v0.5.0: 表示の接続判定は BLE と Wi-Fi (TCP認証済み) の合算にする。
    // これにより Wi-Fi のみの接続でも TXT がそのまま表示される。
    // 下段ラベルは実際に使っている経路を示す (BLE優先)。
    bool tcpUp = tcpAuthed;
    if (!connected && !tcpUp) showLines("SMARTGLASS", "WAIT", "BLE advertising");
    else if (!authorized && !tcpAuthed) showLines("SMARTGLASS", "LOCKED", "Open iPhone app");
    else if (connected) showMessage(currentText, mirrorMode ? "BLE CONN MIR" : "BLE CONNECTED");
    else showMessage(currentText, mirrorMode ? "WIFI CONN MIR" : "WIFI CONNECTED");
    fbFlush();
  }
}

void loop() {
  updateHud();
  delay(20);
}
