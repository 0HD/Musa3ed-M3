// ============================================================
// firmware.ino — Musa3ed (M3) AI Assistant
// Dual-Core FreeRTOS | MAX9814 Mic | OLED UI | Audio-First
// ============================================================
// Core 1: Buttons + OLED + mic recording (never blocks on WiFi)
// Core 0: Screen mirror + /pending poll only
// Voice/Camera HTTP: done on Core 1 after recording finishes
//
// ============================================================

#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "esp_camera.h"
#include "driver/adc.h"
#include "config.h"
#include <math.h>
#include <Preferences.h>
#include <WebServer.h>

Preferences prefs;
String savedSSID = "";
String savedPass = "";
String savedHost = BACKEND_HOST;
String savedKey  = "default-key";

// ── OLED ───────────────────────────────────────────
#define SCREEN_W 128
#define SCREEN_H 64
Adafruit_SSD1306 display(SCREEN_W, SCREEN_H, &Wire, -1);

// ── Camera pins (Freenove WROVER) ──────────────────
#define CAMPD  -1
#define CAMRS  -1
#define CAMXC  21
#define CAMSD  26
#define CAMSC  27
#define CAMV   25
#define CAMH   23
#define CAMP   22
#define CAM0    4
#define CAM1    5
#define CAM2   18
#define CAM3   19
#define CAM4   36
#define CAM5   39
#define CAM6   34
#define CAM7   35

// ── Audio ──────────────────────────────────────────
#define SR        24000
#define PWM_RES   8
#define PWM_FRQ   312500

// ── MAX9814 mic ────────────────────────────────────
#define MIC_SR       8000
#define MIC_MAX_S    30          // Max 30 seconds recording
#define MIC_BUF_N    (MIC_SR * MIC_MAX_S)
#define MIC_CHUNK    800
#define MIC_SIL_RMS  1800
#define MIC_SIL_N    12

// ── Structs / Enums ────────────────────────────────
struct BtnEvent { bool sel, left, right; };
struct DataItem { String id; String text; };

enum App {
  APP_HOME=0, APP_VOICE, APP_CAMERA,
  APP_REMIND, APP_ALARM, APP_CONTACT, APP_NOTES, APP_SETUP,
  APP_N
};

const char* ANAME[] = {"","VOICE","CAMERA","REMIND","ALARM","CONTACT","NOTES","SETUP"};
const char* ASUB[]  = {"","Talk to AI","See & ask","Reminders & tasks","Wake-up","People","Quick notes","Device"};
const char* AEND[]  = {"","","","reminders-and-tasks","alarms","contacts","notes",""};
const int NAPPS = APP_N - 1;

// ── State ──────────────────────────────────────────
int homeIdx = 0;
bool camOK  = false;

volatile bool     aPlay  = false;
volatile uint32_t aIdx   = 0;
volatile uint32_t aLen   = 0;
uint8_t*          aBuf   = NULL;
uint32_t          aLast  = 0;
hw_timer_t*       aTmr   = NULL;
int               volLevel = 10;  // 0-10, used in ISR (main writes, ISR reads)

int16_t* micBuf = nullptr;
volatile bool micBusy = false;

char lastText[512] = "";

volatile bool mirrorDirty = false;
volatile char remoteCmd[24] = "";
volatile char notifType[12] = "";   // "reminder" or "alarm"
volatile char notifMsg[48] = "";    // message to show
volatile bool wifiNeedReconnect = false;
SemaphoreHandle_t mtxMirror;
SemaphoreHandle_t mtxHTTP;

// ── Timer ISR ──────────────────────────────────────
void IRAM_ATTR onTimer() {
  if (aPlay && aIdx < aLen) {
    int s = (int)aBuf[aIdx++] - 128;
    int v = (volLevel <= 0) ? 128 : (128 + s * volLevel / 10);
    if (v < 0) v = 0; else if (v > 255) v = 255;
    ledcWrite(AUDIO_PIN, (uint8_t)v);
  } else if (aPlay) {
    ledcWrite(AUDIO_PIN, 128);
    aPlay = false;
  }
}

// ── Button reading ─────────────────────────────────
#define DEB_MS  180
unsigned long lastBtn = 0;

bool rSel()   { return digitalRead(BTN_SELECT) == LOW; }
bool rLeft()  { return digitalRead(BTN_LEFT)   == LOW; }
bool rRight() {
  if (micBusy) return false;
  return adc1_get_raw(ADC1_CHANNEL_5) < 300;
}

unsigned long wRel(int p) {
  unsigned long t = millis();
  while (digitalRead(p) == LOW && millis() - t < 3000) delay(10);
  return millis() - t;
}
unsigned long wRelR() {
  unsigned long t = millis();
  while (adc1_get_raw(ADC1_CHANNEL_5) < 300 && millis() - t < 3000) delay(10);
  return millis() - t;
}

BtnEvent poll() {
  BtnEvent e = {false, false, false};
  if (millis() - lastBtn < DEB_MS) return e;
  if (rSel())       { unsigned long d = wRel(BTN_SELECT); if (d >= 40) { lastBtn = millis(); e.sel = true; } }
  else if (rLeft())  { unsigned long d = wRel(BTN_LEFT);   if (d >= 40) { lastBtn = millis(); e.left = true; } }
  else if (rRight()) { unsigned long d = wRelR();           if (d >= 40) { lastBtn = millis(); e.right = true; } }
  return e;
}

// ── Display helpers ────────────────────────────────
void hdr(const char* t) {
  display.fillRect(0, 0, 128, 11, SSD1306_WHITE);
  display.setTextColor(SSD1306_BLACK);
  display.setTextSize(1);
  display.setCursor(4, 2);
  display.print(t);
  display.setTextColor(SSD1306_WHITE);
}

void skeys(const char* l, const char* m, const char* r) {
  display.drawLine(0, 53, 127, 53, SSD1306_WHITE);
  display.setTextSize(1);
  display.setCursor(1, 55);  display.print(l);
  if (m[0]) { int x = 64 - strlen(m)*3; display.setCursor(x>0?x:0, 55); display.print(m); }
  if (r[0]) { int x = 127 - strlen(r)*6; display.setCursor(x>0?x:0, 55); display.print(r); }
}

// Big centered status screen
void bigScr(const char* title, const char* big,
            const char* sub = "", const char* kl = "", const char* km = "", const char* kr = "") {
  display.clearDisplay();
  hdr(title);
  display.setTextSize(2);
  int w = strlen(big) * 12;
  display.setCursor((128-w)/2 > 0 ? (128-w)/2 : 0, 18);
  display.print(big);
  if (sub[0]) {
    display.setTextSize(1);
    int sw = strlen(sub) * 6;
    display.setCursor((128-sw)/2 > 0 ? (128-sw)/2 : 0, 38);
    display.print(sub);
  }
  skeys(kl, km, kr);
  display.display();
  mirrorDirty = true;
}

// Text-wrapped screen (single view, no scroll)
void txtScr(const char* title, const char* text,
            const char* kl = "< Back", const char* km = "Replay", const char* kr = "") {
  display.clearDisplay();
  hdr(title);
  display.setTextSize(1);
  display.setTextWrap(true);
  display.setCursor(0, 13);
  char buf[180]; strncpy(buf, text, 179); buf[179] = '\0';
  display.print(buf);
  display.setTextWrap(false);
  skeys(kl, km, kr);
  display.display();
  mirrorDirty = true;
}

// Scrollable text view: content above status bar (y < 53). Right = scroll down, Left = back.
#define TXT_LINE_W  21
#define TXT_LINES   4
#define TXT_MAX_LINES 32
static char txtLines[TXT_MAX_LINES][TXT_LINE_W + 1];
static int txtNumLines = 0;

static void buildTextLines(const char* text) {
  txtNumLines = 0;
  const char* p = text;
  while (txtNumLines < TXT_MAX_LINES && *p) {
    int i = 0;
    while (i < TXT_LINE_W && p[i] && p[i] != '\n') i++;
    if (i > 0) {
      strncpy(txtLines[txtNumLines], p, i); txtLines[txtNumLines][i] = '\0';
      txtNumLines++;
    }
    p += i;
    if (*p == '\n') p++;
  }
}

void txtScrScroll(const char* title, const char* text, int* topLine,
                  const char* kl, const char* km, const char* kr) {
  buildTextLines(text);
  if (*topLine > txtNumLines - TXT_LINES && txtNumLines > TXT_LINES) *topLine = txtNumLines - TXT_LINES;
  if (*topLine < 0) *topLine = 0;
  display.clearDisplay();
  hdr(title);
  display.setTextSize(1);
  for (int i = 0; i < TXT_LINES; i++) {
    int idx = *topLine + i;
    if (idx >= txtNumLines) break;
    display.setCursor(0, 13 + i * 10);
    display.print(txtLines[idx]);
  }
  skeys(kl, km, kr);
  display.display();
  mirrorDirty = true;
}

// ── Icons (16x16, drawn at left side) ──────────────
void icoMic(int x, int y) {
  display.fillRoundRect(x-3, y-7, 6, 10, 2, SSD1306_WHITE);
  display.drawLine(x, y+3, x, y+6, SSD1306_WHITE);
  display.drawLine(x-4, y+6, x+4, y+6, SSD1306_WHITE);
  display.drawPixel(x-5, y+1, SSD1306_WHITE);
  display.drawPixel(x-5, y+0, SSD1306_WHITE);
  display.drawPixel(x+5, y+1, SSD1306_WHITE);
  display.drawPixel(x+5, y+0, SSD1306_WHITE);
  display.drawPixel(x-4, y+2, SSD1306_WHITE);
  display.drawPixel(x+4, y+2, SSD1306_WHITE);
}
void icoCam(int x, int y) {
  display.drawRect(x-7, y-4, 14, 9, SSD1306_WHITE);
  display.drawCircle(x, y, 2, SSD1306_WHITE);
  display.fillRect(x-2, y-6, 4, 2, SSD1306_WHITE);
}
void icoBell(int x, int y) {
  display.drawTriangle(x-6, y+4, x, y-6, x+6, y+4, SSD1306_WHITE);
  display.drawLine(x-6, y+4, x+6, y+4, SSD1306_WHITE);
  display.fillCircle(x, y+6, 1, SSD1306_WHITE);
}
void icoClock(int x, int y) {
  display.drawCircle(x, y, 6, SSD1306_WHITE);
  display.drawLine(x, y, x, y-4, SSD1306_WHITE);
  display.drawLine(x, y, x+3, y, SSD1306_WHITE);
}
void icoPerson(int x, int y) {
  display.drawCircle(x, y-4, 3, SSD1306_WHITE);
  display.drawTriangle(x-5, y+6, x, y-1, x+5, y+6, SSD1306_WHITE);
}
void icoNote(int x, int y) {
  display.drawRect(x-5, y-6, 10, 12, SSD1306_WHITE);
  display.drawLine(x-3, y-3, x+3, y-3, SSD1306_WHITE);
  display.drawLine(x-3, y-1, x+3, y-1, SSD1306_WHITE);
  display.drawLine(x-3, y+1, x+1, y+1, SSD1306_WHITE);
}
void icoGear(int x, int y) {
  display.drawCircle(x, y, 4, SSD1306_WHITE);
  display.drawCircle(x, y, 6, SSD1306_WHITE);
  for (int i = 0; i < 4; i++) {
    float a = i * PI / 2;
    display.drawLine(x+cos(a)*5, y+sin(a)*5, x+cos(a)*7, y+sin(a)*7, SSD1306_WHITE);
  }
}

void icoTask(int x, int y) {
  display.drawRect(x-5, y-5, 10, 10, SSD1306_WHITE);
  display.drawLine(x-3, y, x-1, y+2, SSD1306_WHITE);
  display.drawLine(x-1, y+2, x+3, y-3, SSD1306_WHITE);
}

typedef void (*IcoFn)(int, int);
IcoFn AICO[] = { nullptr, icoMic, icoCam, icoTask, icoBell, icoClock, icoPerson, icoNote, icoGear };

// ── Home screen: icon left, big name right ─────────
void drawHome() {
  int app = homeIdx + 1;
  display.clearDisplay();
  hdr("MUSA3ED");
  // Icon on left at (16, 28)
  if (AICO[app]) AICO[app](16, 30);
  // Big app name on right
  display.setTextSize(2);
  display.setCursor(36, 18);
  display.print(ANAME[app]);
  // Subtitle
  display.setTextSize(1);
  display.setCursor(36, 36);
  display.print(ASUB[app]);
  // Page indicator
  char pg[8]; snprintf(pg, sizeof(pg), "%d/%d", homeIdx+1, NAPPS);
  display.setCursor(128 - strlen(pg)*6, 45);
  display.print(pg);
  skeys("<", "OPEN", ">");
  display.display();
  mirrorDirty = true;
}

// ── WiFi ───────────────────────────────────────────
WebServer server(80);

void runCaptivePortal() {
  WiFi.mode(WIFI_AP);
  WiFi.softAP("M3-Setup");
  bigScr("SETUP", "M3-Setup", "Open 192.168.4.1", "", "", "");
  
  server.on("/", HTTP_GET, []() {
    String html = "<html><body style='font-family:sans-serif;padding:20px;background:#111;color:#eee'>"
                  "<h2>Musa3ed (M3) Config</h2><form method='POST' action='/save'>"
                  "SSID:<br><input name='ssid' value='" + savedSSID + "'><br><br>"
                  "Password:<br><input name='pass' type='password'><br><br>"
                  "Backend IP:<br><input name='host' value='" + savedHost + "'><br><br>"
                  "API Key:<br><input name='key' value='" + savedKey + "'><br><br>"
                  "<input type='submit' value='Save & Reboot'></form></body></html>";
    server.send(200, "text/html", html);
  });
  
  server.on("/save", HTTP_POST, []() {
    prefs.putString("ssid", server.arg("ssid"));
    prefs.putString("pass", server.arg("pass"));
    prefs.putString("host", server.arg("host"));
    prefs.putString("key", server.arg("key"));
    server.send(200, "text/plain", "Saved! Rebooting Musa3ed...");
    delay(1000);
    ESP.restart();
  });
  
  server.begin();
  while(true) { server.handleClient(); delay(10); }
}

bool wifiConnect() {
  int fails = 0;
  while (fails < 3) {
    bigScr("WiFi", "CONNECT", savedSSID.c_str());
    WiFi.begin(savedSSID.c_str(), savedPass.c_str());
    unsigned long t = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - t < 10000) delay(300);
    if (WiFi.status() == WL_CONNECTED) {
      char ip[24]; snprintf(ip, sizeof(ip), "%s", WiFi.localIP().toString().c_str());
      bigScr("WiFi", "OK!", ip);
      delay(600); return true;
    }
    WiFi.disconnect(true); delay(200);
    fails++;
  }
  runCaptivePortal();
  return false;
}

// ── Camera ─────────────────────────────────────────
bool camInit() {
  camera_config_t c;
  c.ledc_channel=LEDC_CHANNEL_1; c.ledc_timer=LEDC_TIMER_1;
  c.pin_d0=CAM0; c.pin_d1=CAM1; c.pin_d2=CAM2; c.pin_d3=CAM3;
  c.pin_d4=CAM4; c.pin_d5=CAM5; c.pin_d6=CAM6; c.pin_d7=CAM7;
  c.pin_xclk=CAMXC; c.pin_pclk=CAMP; c.pin_vsync=CAMV; c.pin_href=CAMH;
  c.pin_sccb_sda=CAMSD; c.pin_sccb_scl=CAMSC;
  c.pin_pwdn=CAMPD; c.pin_reset=CAMRS;
  c.xclk_freq_hz=20000000;
  c.pixel_format=PIXFORMAT_JPEG;
  c.frame_size=FRAMESIZE_VGA;
  c.jpeg_quality=10; c.fb_count=2;
  c.fb_location=CAMERA_FB_IN_PSRAM;
  c.grab_mode=CAMERA_GRAB_LATEST;
  if (esp_camera_init(&c) != ESP_OK) return false;
  sensor_t* s = esp_camera_sensor_get();
  if (s) s->set_vflip(s, 1);
  return true;
}

camera_fb_t* freshFrame() {
  camera_fb_t* f = nullptr;
  for (int i = 0; i < 4; i++) {
    if (f) esp_camera_fb_return(f);
    f = esp_camera_fb_get(); delay(50);
  }
  return f;
}

// ── Audio playback ─────────────────────────────────
void stopAud() { aPlay = false; timerStop(aTmr); ledcWrite(AUDIO_PIN, 0); }

bool playAud() {
  if (!aBuf || aLen == 0) return true;
  aIdx = 0; aPlay = true; timerStart(aTmr);
  while (aPlay) { BtnEvent e = poll(); if (e.left||e.sel||e.right) { stopAud(); return false; } delay(20); }
  stopAud(); return true;
}

// ── Response parsing ───────────────────────────────
// [4B textLen LE][text][audio 8-bit PCM 24kHz]
bool parseResp(HTTPClient* h) {
  int total = h->getSize();
  if (total < 4) return false;
  WiFiClient* s = h->getStreamPtr();
  uint8_t lb[4];
  if (s->readBytes(lb, 4) != 4) return false;
  uint32_t tl = lb[0]|(lb[1]<<8)|(lb[2]<<16)|(lb[3]<<24);
  if (tl > 10000) return false;
  // Text
  char* t = (char*)malloc(tl + 1);
  if (!t) return false;
  uint32_t r = 0;
  unsigned long deadline = millis() + 15000;
  while (r < tl && millis() < deadline) {
    size_t a = s->available();
    if (a) r += s->readBytes(t+r, min(a,(size_t)(tl-r)));
    else delay(1);
  }
  if (r < tl) { free(t); return false; }
  t[tl] = '\0';
  strncpy(lastText, t, sizeof(lastText)-1); lastText[sizeof(lastText)-1] = '\0';
  Serial.printf("[AI] %s\n", t);
  free(t);
  // Audio
  uint32_t al = (uint32_t)total - 4 - tl;
  if (aBuf) { free(aBuf); aBuf = nullptr; }
  aLen = 0;
  if (al > 0 && al < 2000000) {
    aBuf = (uint8_t*)(psramFound() ? ps_malloc(al) : malloc(al));
    if (aBuf) {
      uint32_t ar = 0;
      deadline = millis() + 20000;
      while (ar < al && millis() < deadline) {
        size_t a = s->available();
        if (a) ar += s->readBytes(aBuf+ar, min(a,(size_t)(al-ar)));
        else delay(1);
      }
      aLen = aLast = ar;
    }
  }
  return true;
}

// ── MAX9814 Recording (flexible: press SELECT to stop) ──
int recordMic() {
  micBusy = true;
  int n = 0, silC = 0;
  bool speech = false;
  unsigned long usPerSample = 1000000UL / MIC_SR;
  Serial.println("[MIC] Recording... (SELECT to stop, auto-stop on silence)");
  while (n < MIC_BUF_N) {
    unsigned long t0 = micros();
    // Record one chunk
    for (int i = 0; i < MIC_CHUNK && n < MIC_BUF_N; i++) {
      int raw = adc1_get_raw(ADC1_CHANNEL_5);
      micBuf[n++] = (int16_t)((raw - 2048) * 16);
      while (micros() - t0 < usPerSample * (i+1)) { /* spin */ }
    }
    // RMS of last chunk
    int64_t sum2 = 0;
    int base = n > MIC_CHUNK ? n - MIC_CHUNK : 0;
    for (int i = base; i < n; i++) sum2 += (int64_t)micBuf[i] * micBuf[i];
    int rms = (int)sqrt((double)sum2 / MIC_CHUNK);
    if (rms > MIC_SIL_RMS) { speech = true; silC = 0; }
    else if (speech) { silC++; if (silC >= MIC_SIL_N) break; }
    // Cancel: Left button aborts recording
    if (rLeft()) { n = 0; break; }
    // Stop: SELECT button ends recording (manual stop)
    if (rSel()) {
      unsigned long d = wRel(BTN_SELECT);
      if (d >= 40) break;  // User pressed SELECT to stop
    }
    // Progress UI
    float secs = n / (float)MIC_SR;
    int pct = (n * 100) / MIC_BUF_N;
    display.clearDisplay();
    hdr("VOICE");
    display.setTextSize(2);
    display.setCursor(10, 16);
    display.print("LISTEN");
    // Time indicator
    display.setTextSize(1);
    char timeBuf[16];
    snprintf(timeBuf, sizeof(timeBuf), "%.1fs", secs);
    display.setCursor(100, 16);
    display.print(timeBuf);
    // Progress bar
    display.drawRect(4, 38, 120, 8, SSD1306_WHITE);
    display.fillRect(4, 38, pct * 120 / 100, 8, SSD1306_WHITE);
    // RMS level indicator
    int barH = min(rms / 200, 12);
    display.fillRect(110, 28-barH, 8, barH, SSD1306_WHITE);
    skeys("CANCEL", "STOP", "");
    display.display();
    mirrorDirty = true;
  }
  micBusy = false;
  Serial.printf("[MIC] %d samples (%.1fs)\n", n, n/(float)MIC_SR);
  return n;
}

// Build WAV from micBuf
uint8_t* makeWAV(int samples, int* outSz) {
  int dSz = samples * 2, total = dSz + 44;
  uint8_t* w = (uint8_t*)(psramFound() ? ps_malloc(total) : malloc(total));
  if (!w) return nullptr;
  uint32_t br = MIC_SR * 2;
  memcpy(w, "RIFF", 4);
  uint32_t cs = total-8; memcpy(w+4,&cs,4);
  memcpy(w+8, "WAVEfmt ", 8);
  uint32_t s1=16; memcpy(w+16,&s1,4);
  uint16_t af=1; memcpy(w+20,&af,2);
  uint16_t ch=1; memcpy(w+22,&ch,2);
  uint32_t sr=MIC_SR; memcpy(w+24,&sr,4);
  memcpy(w+28,&br,4);
  uint16_t ba=2; memcpy(w+32,&ba,2);
  uint16_t bp=16; memcpy(w+34,&bp,2);
  memcpy(w+36, "data", 4);
  uint32_t ds=dSz; memcpy(w+40,&ds,4);
  memcpy(w+44, micBuf, dSz);
  *outSz = total;
  return w;
}

// ── HTTP helpers ───────────────────────────────────
String bURL() { return "http://" + savedHost + ":" + String(BACKEND_PORT); }

// Send WAV, get response
bool doVoice(int samples) {
  if (samples < MIC_SR / 2) {
    // Too short — get canned response
    if (xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(5000)) == pdTRUE) {
      HTTPClient h; h.begin(bURL() + "/ask-silent"); h.setTimeout(8000);
      h.addHeader("X-API-Key", savedKey);
      bool ok = false;
      if (h.GET() == 200) ok = parseResp(&h);
      h.end(); xSemaphoreGive(mtxHTTP);
      return ok;
    }
    return false;
  }
  int wsz = 0;
  uint8_t* wav = makeWAV(samples, &wsz);
  if (!wav) return false;
  bigScr("VOICE", "THINKING", "Please wait...");
  bool ok = false;
  if (xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(8000)) == pdTRUE) {
    HTTPClient h; h.begin(bURL() + "/ask-esp32-audio");
    h.addHeader("X-API-Key", savedKey);
    h.addHeader("Content-Type", "audio/wav");
    h.setTimeout(30000);
    int code = h.POST(wav, wsz);
    free(wav);
    if (code == 200) ok = parseResp(&h);
    else Serial.printf("[VOICE] HTTP %d\n", code);
    h.end(); xSemaphoreGive(mtxHTTP);
  } else { free(wav); }
  return ok;
}

// Cache-only: send JPEG to backend, no AI. Returns true if 200.
bool doCameraCache() {
  if (!camOK) return false;
  bigScr("CAMERA", "CAPTURE", "Hold still...");
  delay(200);
  camera_fb_t* f = freshFrame();
  if (!f) return false;
  bool ok = false;
  if (xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(5000)) == pdTRUE) {
    HTTPClient h; h.begin(bURL() + "/see-cache");
    h.addHeader("X-API-Key", savedKey);
    h.addHeader("Content-Type", "image/jpeg");
    h.setTimeout(15000);
    int code = h.POST(f->buf, f->len);
    esp_camera_fb_return(f);
    ok = (code == 200);
    h.end(); xSemaphoreGive(mtxHTTP);
  } else { esp_camera_fb_return(f); }
  return ok;
}

// Run cached image with mode (no body). Returns true if response parsed.
bool doCameraModeOnly(const char* mode) {
  if (xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(8000)) != pdTRUE) return false;
  HTTPClient h; h.begin(bURL() + "/see?mode=" + String(mode));
  h.addHeader("X-API-Key", savedKey);
  h.addHeader("Content-Type", "image/jpeg");
  h.setTimeout(30000);
  int code = h.POST((uint8_t*)"", 0);
  bool ok = (code == 200 && parseResp(&h));
  h.end(); xSemaphoreGive(mtxHTTP);
  return ok;
}

// Send voice WAV to backend with cached image. Returns true if response parsed.
bool doCameraWithVoice() {
  int n = recordMic();
  if (n < MIC_SR / 2) return false;
  int wsz = 0;
  uint8_t* wav = makeWAV(n, &wsz);
  if (!wav) return false;
  bigScr("CAMERA", "ANALYZE", "Please wait...");
  bool ok = false;
  if (xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(8000)) == pdTRUE) {
    HTTPClient h; h.begin(bURL() + "/see-with-voice");
    h.addHeader("X-API-Key", savedKey);
    h.addHeader("Content-Type", "audio/wav");
    h.setTimeout(30000);
    int code = h.POST(wav, wsz);
    free(wav);
    if (code == 200) ok = parseResp(&h);
    h.end(); xSemaphoreGive(mtxHTTP);
  } else { free(wav); }
  return ok;
}

// Send voice message to a user (contact with linked account). Returns true if 200.
bool doSendMessage(const String& toUserId) {
  int n = recordMic();
  if (n < MIC_SR / 2) return false;
  int wsz = 0;
  uint8_t* wav = makeWAV(n, &wsz);
  if (!wav) return false;
  bool ok = false;
  if (xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(8000)) == pdTRUE) {
    HTTPClient h;
    h.begin(bURL() + "/messages?to_user_id=" + toUserId);
    h.addHeader("X-API-Key", savedKey);
    h.addHeader("Content-Type", "audio/wav");
    h.setTimeout(15000);
    int code = h.POST(wav, wsz);
    free(wav);
    ok = (code == 200);
    h.end(); xSemaphoreGive(mtxHTTP);
  } else { free(wav); }
  return ok;
}

// ── Core 0: screen mirror + /pending poll ──────────
void core0Task(void* pv) {
  String base = bURL();
  unsigned long lastMirror = 0, lastPoll = 0;
  while (true) {
    if (WiFi.status() != WL_CONNECTED) {
      wifiNeedReconnect = true;
      vTaskDelay(pdMS_TO_TICKS(2000));
      continue;
    }

    // Screen mirror (max every 600ms)
    if (mirrorDirty && millis() - lastMirror >= 600) {
      if (xSemaphoreTake(mtxMirror, pdMS_TO_TICKS(50)) == pdTRUE) {
        const uint8_t* fb = display.getBuffer();
        if (fb && xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(100)) == pdTRUE) {
          HTTPClient h; h.begin(base + "/screen-update");
          h.addHeader("X-API-Key", savedKey);
          h.addHeader("Content-Type", "application/octet-stream");
          h.setTimeout(400); h.POST((uint8_t*)fb, 1024); h.end();
          xSemaphoreGive(mtxHTTP);
          mirrorDirty = false; lastMirror = millis();
        }
        xSemaphoreGive(mtxMirror);
      }
    }

    // Remote command poll (every 600ms)
    if (millis() - lastPoll >= 600 && remoteCmd[0] == '\0') {
      lastPoll = millis();
      if (xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(50)) == pdTRUE) {
        HTTPClient h; h.begin(base + "/pending"); h.setTimeout(400);
        h.addHeader("X-API-Key", savedKey);
        int c = h.GET();
        if (c == 200) {
          String cmd = h.getString(); cmd.trim();
          if (cmd != "none" && cmd.length() > 0) {
            if (cmd.startsWith("reminder|") || cmd.startsWith("alarm|")) {
              int p0 = cmd.indexOf('|');
              int p1 = cmd.indexOf('|', p0 + 1);
              if (p0 >= 0 && p1 > p0) {
                snprintf((char*)notifType, 12, "%s", cmd.startsWith("reminder") ? "reminder" : "alarm");
                String msg = cmd.substring(p1 + 1); msg.trim();
                strncpy((char*)notifMsg, msg.c_str(), 47); notifMsg[47] = '\0';
              }
            } else if (cmd.length() < 24)
              snprintf((char*)remoteCmd, 24, "%s", cmd.c_str());
          }
        }
        h.end(); xSemaphoreGive(mtxHTTP);
      }
    }
    vTaskDelay(pdMS_TO_TICKS(50));
  }
}

// ── Post-response UI: audio-first, then READY (speak again). Replay / More (scrollable text) / Back
void handleResp(const char* title) {
  if (aLen > 0) {
    bigScr(title, "PLAYING", "", "Stop", "", "");
    playAud();
  }
  // Ready screen — default is speak again; Back / Replay / More
  bigScr(title, "READY", "", "< Back", "Replay", "More");
  while (true) {
    BtnEvent e = poll();
    if (e.left) return;
    if (e.sel && aLast > 0) {
      aLen = aLast;
      bigScr(title, "PLAYING", "", "Stop", "", "");
      playAud();
      bigScr(title, "READY", "", "< Back", "Replay", "More");
    }
    if (e.right) {
      int topLine = 0;
      txtScrScroll(title, lastText, &topLine, "< Back", "Replay", "More>");
      while (true) {
        BtnEvent e2 = poll();
        if (e2.left) break;
        if (e2.right) {
          topLine++;
          txtScrScroll(title, lastText, &topLine, "< Back", "Replay", "More>");
        }
        if (e2.sel && aLast > 0) { aLen = aLast; playAud(); }
        delay(25);
      }
      bigScr(title, "READY", "", "< Back", "Replay", "More");
    }
    if (remoteCmd[0]) {
      char rc[24]; strncpy(rc, (const char*)remoteCmd, 24); memset((char*)remoteCmd, 0, 24);
      if (strcmp(rc, "replay") == 0 && aLast > 0) { aLen = aLast; playAud(); bigScr(title, "READY", "", "< Back", "Replay", "More"); }
    }
    delay(25);
  }
}

// ── App: Voice ─────────────────────────────────────
void appVoice() {
  while (true) {
    bigScr("VOICE", "READY", "", "< Back", "SPEAK", "");
    while (true) {
      BtnEvent e = poll();
      if (e.left) return;
      if (e.sel) break;
      if (remoteCmd[0]) {
        char rc[24]; strncpy(rc, (const char*)remoteCmd, 24); memset((char*)remoteCmd, 0, 24);
        if (strcmp(rc, "voice")==0 || strcmp(rc, "nav_select")==0) break;
        if (strcmp(rc, "nav_left")==0) return;
      }
      delay(25);
    }
    int n = recordMic();
    if (n == 0) { bigScr("VOICE", "CANCEL", ""); delay(600); continue; }
    if (doVoice(n)) handleResp("VOICE");
    else { bigScr("VOICE", "ERROR", "Try again", "< Back", "Retry", ""); delay(1200); }
  }
}

// ── App: Camera ────────────────────────────────────
// Post-capture options: Voice, Analyze, Describe, Read, Identify, Discard, Retake
#define CAM_OPTS 7
static const char* camOptLbl[] = {"Voice","Analyze","Describe","Read","Identify","Discard","Retake"};
static const char* camOptId[] = {"voice","analyze","describe","read","identify","",""};

void appCamera() {
  if (!camOK) { bigScr("CAMERA", "N/A", "Camera failed", "< Back", "", ""); delay(1500); return; }
  while (true) {
    // Single shutter screen
    bigScr("CAMERA", "SHOOT", "", "< Back", "SHOOT", "");
    BtnEvent e;
    while (true) {
      e = poll();
      if (e.left) return;
      if (e.sel) break;
      delay(25);
    }
    if (!doCameraCache()) {
      bigScr("CAMERA", "ERROR", "", "< Back", "", ""); delay(1200);
      continue;
    }
    // Post-capture: what to do?
    int opt = 0;
    while (true) {
      bigScr("CAMERA", "PHOTO", camOptLbl[opt], "< Back", "Choose", "Next>");
      while (true) {
        e = poll();
        if (e.left) { opt = (opt - 1 + CAM_OPTS) % CAM_OPTS; break; }
        if (e.right) { opt = (opt + 1) % CAM_OPTS; break; }
        if (e.sel) {
          if (strcmp(camOptId[opt], "voice") == 0) {
            bigScr("CAMERA", "VOICE", "Speak now...", "Cancel", "Stop", "");
            if (doCameraWithVoice()) handleResp("CAMERA");
            else { bigScr("CAMERA", "ERROR", "", "< Back", "", ""); delay(1200); }
            break;
          }
          if (strcmp(camOptId[opt], "") != 0) {
            bigScr("CAMERA", "ANALYZE", "Please wait...");
            if (doCameraModeOnly(camOptId[opt])) handleResp("CAMERA");
            else { bigScr("CAMERA", "ERROR", "", "< Back", "", ""); delay(1200); }
            break;
          }
          // Discard or Retake: back to SHOOT
          break;
        }
        delay(25);
      }
      if (e.sel) {
        if (opt == 5 || opt == 6) break;  // Discard or Retake -> exit inner, go to SHOOT
        else continue;  // after handleResp we're back in post-capture; show menu again
      }
    }
  }
}

// ── App: Data (Reminders/Alarms/Contacts/Notes/Tasks) ──
void appData(App app) {
  const char* title = ANAME[app];
  const char* ep = AEND[app];

  // Loading animation
  for (int dot = 0; dot < 3; dot++) {
    char msg[12]; snprintf(msg, sizeof(msg), "LOADING%.*s", dot+1, "...");
    bigScr(title, msg, "");
    delay(150);
  }

  String body = "";
  if (xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(5000)) == pdTRUE) {
    HTTPClient h; h.begin(bURL() + "/" + ep + "?fmt=lines"); h.setTimeout(3000);
    h.addHeader("X-API-Key", savedKey);
    int code = h.GET();
    if (code == 200) body = h.getString();
    else Serial.printf("[DATA] HTTP %d for %s\n", code, ep);
    h.end(); xSemaphoreGive(mtxHTTP);
  }

  DataItem items[30];
  int nItems = 0;
  bool combined = (strcmp(ep, "reminders-and-tasks") == 0);
  if (!body.isEmpty() && body.indexOf("|") >= 0) {
    int start = 0;
    while (start < (int)body.length() && nItems < 30) {
      int lend = body.indexOf('\n', start);
      if (lend == -1) lend = body.length();
      String line = body.substring(start, lend);
      if (combined) {
        int p0 = line.indexOf('|');
        int p1 = line.indexOf('|', p0 + 1);
        if (p0 > 0 && p1 > p0) {
          String type = line.substring(0, p0);
          String id = line.substring(p0 + 1, p1);
          String rest = line.substring(p1 + 1);
          items[nItems].id = (type == "R" ? "reminders:" : "tasks:") + id;
          items[nItems].text = rest;
          nItems++;
        }
      } else if (strcmp(ep, "contacts") == 0) {
        int p0 = line.indexOf('|');
        int p1 = line.indexOf('|', p0 + 1);
        if (p0 > 0) {
          items[nItems].id = line.substring(0, p0);
          items[nItems].text = line.substring(p0 + 1, p1 > 0 ? p1 : line.length());
          if (p1 > p0) {
            String uid = line.substring(p1 + 1); uid.trim();
            if (uid.length() > 0) items[nItems].id += ":" + uid;
          }
          nItems++;
        }
      } else {
        int sep = line.indexOf('|');
        if (sep > 0) {
          items[nItems].id = line.substring(0, sep);
          items[nItems].text = line.substring(sep + 1);
          nItems++;
        }
      }
      start = lend + 1;
    }
  }

  if (nItems == 0) {
    txtScr(title, "No items yet.\nUse Voice to add!", "< Back", "", "");
    while (true) { BtnEvent e = poll(); if (e.left || e.sel) return; delay(25); }
  }

  int selIdx = 0;
  int topIdx = 0;
  while (true) {
    display.clearDisplay();
    hdr(title);
    display.setTextSize(1);

    // Scroll indicators
    if (topIdx > 0) { display.setCursor(120, 13); display.print("^"); }
    if (topIdx + 4 < nItems) { display.setCursor(120, 49); display.print("v"); }

    for (int i = 0; i < 4; i++) {
      int idx = topIdx + i;
      if (idx >= nItems) break;
      int y = 14 + i * 10;
      if (idx == selIdx) {
        display.fillRect(0, y-1, 118, 9, SSD1306_WHITE);
        display.setTextColor(SSD1306_BLACK);
      } else {
        display.setTextColor(SSD1306_WHITE);
      }
      display.setCursor(2, y);
      String t = items[idx].text;
      if (t.length() > 19) t = t.substring(0, 17) + "..";
      display.print(t);
    }
    display.setTextColor(SSD1306_WHITE);
    skeys("< Up", "VIEW", "Down >");
    display.display();
    mirrorDirty = true;

    while (true) {
      BtnEvent e = poll();
      if (remoteCmd[0]) {
        char rc[24]; strncpy(rc, (const char*)remoteCmd, 24); rc[23] = '\0'; memset((char*)remoteCmd, 0, 24);
        if (strcmp(rc, "nav_left") == 0 && selIdx == 0 && topIdx == 0) return;
      }
      if (e.left) {
        if (selIdx == 0 && topIdx == 0) return;  // Back to home
        selIdx = (selIdx - 1 + nItems) % nItems;
        if (selIdx < topIdx) topIdx = selIdx;
        else if (selIdx >= topIdx + 4) topIdx = selIdx - 3;
        break;
      }
      if (e.right) {
        selIdx = (selIdx + 1) % nItems;
        if (selIdx >= topIdx + 4) topIdx = selIdx - 3;
        else if (selIdx < topIdx) topIdx = selIdx;
        break;
      }
      if (e.sel) {
        // Detail view: show full text; contacts with linked user get "Message" on Right
        bool hasMessage = (app == APP_CONTACT && items[selIdx].id.indexOf(':') > 0);
        const char* kr = hasMessage ? "Message" : "";
        txtScr(title, items[selIdx].text.c_str(), "< Back", "DELETE", kr);
        bool inDetail = true;
        while (inDetail) {
          BtnEvent e2 = poll();
          if (e2.left) { inDetail = false; break; }
          if (e2.right) {
            if (hasMessage) {
              String idStr = items[selIdx].id;
              int colon = idStr.indexOf(':');
              if (colon > 0) {
                String toUid = idStr.substring(colon + 1);
                bigScr(title, "VOICE", "Speak message...", "Cancel", "Stop", "");
                if (doSendMessage(toUid)) bigScr(title, "SENT", "");
                else bigScr(title, "ERROR", "Try again");
                delay(1500);
              }
            }
            inDetail = false;
            break;
          }
          if (e2.sel) {
            // Delete confirmation
            bigScr(title, "DELETE?", items[selIdx].text.substring(0,16).c_str(), "No", "", "Yes");
            while (true) {
              BtnEvent e3 = poll();
              if (e3.left) { inDetail = false; break; }
              if (e3.right || e3.sel) {
                bigScr(title, "DELETING", "");
                String idStr = items[selIdx].id;
                int colon = idStr.indexOf(':');
                String delEp, delId;
                if (strcmp(ep, "contacts") == 0) {
                  delEp = "contacts";
                  delId = (colon > 0) ? idStr.substring(0, colon) : idStr;
                } else {
                  delEp = (colon > 0) ? idStr.substring(0, colon) : String(ep);
                  delId = (colon > 0) ? idStr.substring(colon + 1) : idStr;
                }
                if (xSemaphoreTake(mtxHTTP, pdMS_TO_TICKS(5000)) == pdTRUE) {
                  HTTPClient h; h.begin(bURL() + "/" + delEp + "?id=" + delId);
                  h.setTimeout(3000); h.addHeader("X-API-Key", savedKey);
                  h.sendRequest("DELETE"); h.end(); xSemaphoreGive(mtxHTTP);
                }
                appData(app);
                return;
              }
              delay(25);
            }
            break;
          }
          delay(25);
        }
        break;
      }
      delay(25);
    }
  }
}

// ── App: Settings ──────────────────────────────────
void appSetup() {
  while (true) {
    char l1[22]; snprintf(l1, sizeof(l1), "IP: %s", WiFi.localIP().toString().c_str());
    display.clearDisplay();
    hdr("SETUP");
    display.setTextSize(1);
    display.setCursor(0, 14); display.print(l1);
    display.setCursor(0, 24); display.print("Srv:"); display.print(savedHost);
    display.setCursor(0, 34); display.print("Net:"); display.print(savedSSID);
    display.setCursor(0, 44); display.print("Vol:"); display.print(volLevel);
    skeys("< Back", "Vol-", "Vol+ >");
    display.display(); mirrorDirty = true;
    BtnEvent e;
    while (true) {
      e = poll();
      if (e.left) {
        if (volLevel > 0) { volLevel--; prefs.putInt("vol", volLevel); }
        else return;
        break;
      }
      if (e.right) {
        if (volLevel < 10) { volLevel++; prefs.putInt("vol", volLevel); }
        break;
      }
      if (e.sel) {
        prefs.clear();
        bigScr("SETUP", "RESET OK", "Rebooting...");
        delay(1000);
        ESP.restart();
      }
      delay(25);
    }
  }
}

// ── Home loop ──────────────────────────────────────
App runHome() {
  drawHome();
  while (true) {
    // Pending reminder/alarm notification
    if (notifType[0]) {
      char ntype[12]; strncpy(ntype, (const char*)notifType, 12); ntype[11] = '\0';
      char nmsg[48]; strncpy(nmsg, (const char*)notifMsg, 48); nmsg[47] = '\0';
      memset((char*)notifType, 0, 12); memset((char*)notifMsg, 0, 48);
      bigScr(ntype, nmsg, "", "", "Dismiss", "");
      while (true) { BtnEvent e = poll(); if (e.sel || e.left) break; delay(25); }
      drawHome();
      continue;
    }
    // WiFi reconnection (Core 0 sets the flag, Core 1 reconnects here)
    if (wifiNeedReconnect) {
      Serial.println("[WIFI] Reconnecting...");
      wifiConnect();
      wifiNeedReconnect = false;
      drawHome();
    }
    // Remote nav and notifications (reminder|id|msg, alarm|id|msg)
    if (remoteCmd[0]) {
      char rc[24]; rc[23] = '\0'; strncpy(rc, (const char*)remoteCmd, 23); memset((char*)remoteCmd, 0, 24);
      if (strncmp(rc, "reminder|", 9) == 0 || strncmp(rc, "alarm|", 6) == 0) {
        const char* title = (strncmp(rc, "reminder|", 9) == 0) ? "REMINDER" : "ALARM";
        const char* p = strchr(rc, '|');
        if (p) p = strchr(p + 1, '|');
        const char* msg = (p && p[1]) ? (p + 1) : rc;
        char buf[18]; strncpy(buf, msg, 17); buf[17] = '\0';
        bigScr(title, buf, "", "Dismiss", "", "");
        while (true) { BtnEvent e2 = poll(); if (e2.sel || e2.left) break; delay(25); }
        drawHome();
      } else if (strcmp(rc,"nav_right")==0)    { homeIdx=(homeIdx+1)%NAPPS; drawHome(); }
      else if (strcmp(rc,"nav_left")==0) { homeIdx=(homeIdx-1+NAPPS)%NAPPS; drawHome(); }
      else if (strcmp(rc,"nav_select")==0) return (App)(homeIdx+1);
      else if (strcmp(rc,"voice")==0)   return APP_VOICE;
      else if (strcmp(rc,"camera")==0)  return APP_CAMERA;
    }
    // Serial config from companion app
    if (Serial.available()) {
      String s = Serial.readStringUntil('\n');
      s.trim();
      if (s.startsWith("CFG|")) {
        int p1 = s.indexOf('|', 4);
        int p2 = s.indexOf('|', p1+1);
        int p3 = s.indexOf('|', p2+1);
        if (p1>0 && p2>0 && p3>0) {
          prefs.putString("ssid", s.substring(4, p1));
          prefs.putString("pass", s.substring(p1+1, p2));
          prefs.putString("host", s.substring(p2+1, p3));
          prefs.putString("key",  s.substring(p3+1));
          Serial.println("OK|CONFIG_SAVED");
          delay(500);
          ESP.restart();
        }
      }
    }

    BtnEvent e = poll();
    if (e.right) { homeIdx=(homeIdx+1)%NAPPS; drawHome(); }
    else if (e.left) { homeIdx=(homeIdx-1+NAPPS)%NAPPS; drawHome(); }
    else if (e.sel) return (App)(homeIdx+1);
    delay(20);
  }
}

// ── Setup ──────────────────────────────────────────
void setup() {
  Serial.begin(115200); delay(800);
  Serial.println("\n=== Musa3ed (M3) v7 ===");

  mtxMirror = xSemaphoreCreateMutex();
  mtxHTTP   = xSemaphoreCreateMutex();

  prefs.begin("m3", false);
  savedSSID = prefs.getString("ssid", "");
  savedPass = prefs.getString("pass", "");
  savedHost = prefs.getString("host", BACKEND_HOST);
  savedKey  = prefs.getString("key", "default-key");
  volLevel  = prefs.getInt("vol", 10);
  if (volLevel < 0 || volLevel > 10) volLevel = 10;

  Wire.begin(DISPLAY_SDA, DISPLAY_SCL);
  if (display.begin(SSD1306_SWITCHCAPVCC, 0x3C)) Serial.println("OLED OK");
  bigScr("MUSA3ED", "BOOT", "");

  pinMode(BTN_SELECT, INPUT_PULLUP);
  pinMode(BTN_LEFT,   INPUT_PULLUP);
  adc1_config_width(ADC_WIDTH_BIT_12);
  adc1_config_channel_atten(ADC1_CHANNEL_5, ADC_ATTEN_DB_11);
  Serial.printf("BTN: SEL=%d LEFT=%d RIGHT=%d(ADC)\n", BTN_SELECT, BTN_LEFT, BTN_RIGHT);

  micBuf = (int16_t*)(psramFound() ? ps_malloc(MIC_BUF_N*2) : malloc(MIC_BUF_N*2));
  Serial.printf("MIC buf: %d bytes %s\n", MIC_BUF_N*2, micBuf ? "OK" : "FAIL");

  ledcAttach(AUDIO_PIN, PWM_FRQ, PWM_RES);
  ledcWrite(AUDIO_PIN, 0);
  aTmr = timerBegin(1000000);
  timerAttachInterrupt(aTmr, &onTimer);
  timerAlarm(aTmr, 1000000/SR, true, 0);
  timerStop(aTmr);

  bigScr("MUSA3ED", "CAMERA", "");
  camOK = camInit();
  Serial.printf("CAM: %s\n", camOK ? "OK" : "FAIL");

  wifiConnect();

  xTaskCreatePinnedToCore(core0Task, "C0", 8192, NULL, 1, NULL, 0);
  Serial.println("Core 0 started");

  drawHome();
  Serial.println(">> READY\n");
}

void loop() {
  App a = runHome();
  switch (a) {
    case APP_VOICE:   appVoice(); break;
    case APP_CAMERA:  appCamera(); break;
    case APP_REMIND:  appData(APP_REMIND); break;
    case APP_ALARM:   appData(APP_ALARM); break;
    case APP_CONTACT: appData(APP_CONTACT); break;
    case APP_NOTES:   appData(APP_NOTES); break;
    case APP_SETUP:   appSetup(); break;
    default: break;
  }
  drawHome();
}
