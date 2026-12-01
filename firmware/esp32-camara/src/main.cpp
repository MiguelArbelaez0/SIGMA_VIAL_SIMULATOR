#include <Arduino.h>
#include <esp_camera.h>
#if defined(SIGMA_CAMARA_USB) || defined(SIGMA_CAMARA_RELAY)
#include <img_converters.h>
#include "north_queue.h"

NorthQueue northQueue;
uint8_t* rgb = nullptr;
bool fastFrame = false;
uint32_t fastSince = 0;

void endFastFrame() {
    if (fastFrame) {
        Serial.flush();
        Serial.updateBaudRate(460800);
        fastFrame = false;
    }
}
#endif
bool cameraReady = false;
camera_config_t cameraConfig{};
uint8_t failedFrames = 0;
uint32_t nextCameraRetry = 0;

bool initializeCamera() {
    esp_err_t err = esp_camera_init(&cameraConfig);
    if (err != ESP_OK && cameraConfig.frame_size != FRAMESIZE_QVGA) {
        esp_camera_deinit();
        cameraConfig.frame_size = FRAMESIZE_QVGA;
        cameraConfig.jpeg_quality = 12;
        cameraConfig.fb_count = 1;
        err = esp_camera_init(&cameraConfig);
    }
    cameraReady = err == ESP_OK;
    if (!cameraReady) {
        Serial.printf("ERROR camara: %s\n", esp_err_to_name(err));
        nextCameraRetry = millis() + 3000;
        return false;
    }
    failedFrames = 0;
    return true;
}

#ifndef SIGMA_CAMARA_USB
#include <WiFi.h>
#include <esp_http_server.h>
#ifndef CAMERA_SLOT_ID
#define CAMERA_SLOT_ID 0
#endif
#ifndef CAMERA_IP_SUFFIX
#define CAMERA_IP_SUFFIX 240
#endif
#ifdef SIGMA_CAMARA_PRESENTACION
#include "ap_local.h"
constexpr char SSID[] = SIGMA_AP_SSID;
#define CAMERA_PASSWORD SIGMA_AP_PASSWORD
#else
#include <ESPmDNS.h>
#include "wifi_local.h"
constexpr char SSID[] = "Estudiantes-CEIPA";
#define CAMERA_PASSWORD SIGMA_WIFI_PASSWORD
constexpr const char* cameraNames[] = {
    "sigma-cam-norte", "sigma-cam-sur", "sigma-cam-oriente", "sigma-cam-occidente"
};
static_assert(CAMERA_SLOT_ID >= 0 && CAMERA_SLOT_ID < 4, "Acceso de camara invalido");
#endif
httpd_handle_t server = nullptr;
IPAddress announced;
constexpr uint8_t cameraSlot = CAMERA_SLOT_ID;
constexpr uint8_t cameraIpSuffix = CAMERA_IP_SUFFIX;
uint32_t nextProcessorFrame = 0;
uint32_t nextWifiReconnect = 0;
int lastWifiStatus = -2;
bool uplinkAnnounced = false;
uint32_t nextUplinkDiagnostic = 0;
#ifdef SIGMA_CAMARA_PRESENTACION
const IPAddress processorIP(192, 168, 4, 1);
#else
IPAddress processorIP;
uint32_t nextLookup = 0;
#endif

void forwardFrameToProcessor(const camera_fb_t* frame) {
    if (!WiFi.isConnected() || static_cast<int32_t>(millis() - nextProcessorFrame) < 0) return;
    nextProcessorFrame = millis() + 1600;
    if (!frame || frame->format != PIXFORMAT_JPEG) return;
#ifndef SIGMA_CAMARA_PRESENTACION
    if (processorIP == IPAddress()) {
        if (static_cast<int32_t>(millis() - nextLookup) < 0) return;
        nextLookup = millis() + 5000;
        processorIP = MDNS.queryHost("sigma-procesador", 300);
        if (processorIP == IPAddress()) return;
    }
#endif
    WiFiClient client;
    client.setTimeout(500);
    if (client.connect(processorIP, 5051, 400)) {
        uint8_t header[13] = {'S', 'V', 'I', '1', cameraSlot};
        header[5] = static_cast<uint8_t>(frame->width);
        header[6] = static_cast<uint8_t>(frame->width >> 8);
        header[7] = static_cast<uint8_t>(frame->height);
        header[8] = static_cast<uint8_t>(frame->height >> 8);
        const uint32_t length = frame->len;
        header[9] = static_cast<uint8_t>(length);
        header[10] = static_cast<uint8_t>(length >> 8);
        header[11] = static_cast<uint8_t>(length >> 16);
        header[12] = static_cast<uint8_t>(length >> 24);
        const bool sent = client.write(header, sizeof(header)) == sizeof(header) &&
            client.write(frame->buf, frame->len) == frame->len;
        if (sent) client.flush();
        client.stop();
        if (sent && !uplinkAnnounced) {
            Serial.printf("UPLINK slot=%u OK bytes=%u\n", cameraSlot,
                          static_cast<unsigned>(frame->len));
            uplinkAnnounced = true;
        }
    } else {
#ifndef SIGMA_CAMARA_PRESENTACION
        processorIP = IPAddress();
#endif
        if (static_cast<int32_t>(millis() - nextUplinkDiagnostic) >= 0) {
            nextUplinkDiagnostic = millis() + 5000;
            Serial.printf("UPLINK slot=%u sin respuesta TCP 5051\n", cameraSlot);
        }
    }
}

esp_err_t stream(httpd_req_t* req) {
    esp_err_t result = httpd_resp_set_type(req, "multipart/x-mixed-replace; boundary=frame");
    while (result == ESP_OK && WiFi.isConnected()) {
        camera_fb_t* frame = esp_camera_fb_get();
        if (!frame) return ESP_FAIL;
        char header[96];
        int length = snprintf(header, sizeof(header),
            "--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n",
            static_cast<unsigned>(frame->len));
        result = httpd_resp_send_chunk(req, header, length);
        if (result == ESP_OK) {
            result = httpd_resp_send_chunk(req, reinterpret_cast<const char*>(frame->buf), frame->len);
        }
        esp_camera_fb_return(frame);
        if (result == ESP_OK) result = httpd_resp_send_chunk(req, "\r\n", 2);
        delay(10);
    }
    return result;
}
#endif

void setup() {
#if defined(SIGMA_CAMARA_USB) || defined(SIGMA_CAMARA_RELAY)
    Serial.begin(460800);
    Serial.setTimeout(250);
#else
    Serial.begin(115200);
#endif
    cameraConfig.ledc_channel = LEDC_CHANNEL_0;
    cameraConfig.ledc_timer = LEDC_TIMER_0;
    // Freenove ESP32-WROVER-DEV, camera header (WROVER-KIT mapping).
    cameraConfig.pin_pwdn = -1;
    cameraConfig.pin_reset = -1;
    cameraConfig.pin_xclk = 21;
    cameraConfig.pin_sccb_sda = 26;
    cameraConfig.pin_sccb_scl = 27;
    cameraConfig.pin_d0 = 4;
    cameraConfig.pin_d1 = 5;
    cameraConfig.pin_d2 = 18;
    cameraConfig.pin_d3 = 19;
    cameraConfig.pin_d4 = 36;
    cameraConfig.pin_d5 = 39;
    cameraConfig.pin_d6 = 34;
    cameraConfig.pin_d7 = 35;
    cameraConfig.pin_vsync = 25;
    cameraConfig.pin_href = 23;
    cameraConfig.pin_pclk = 22;
    cameraConfig.xclk_freq_hz = 20000000;
    cameraConfig.pixel_format = PIXFORMAT_JPEG;
    cameraConfig.frame_size = FRAMESIZE_QVGA;
    cameraConfig.jpeg_quality = 12;
#ifdef SIGMA_CAMARA_USB
    if (psramFound()) {
        cameraConfig.frame_size = FRAMESIZE_VGA;
        cameraConfig.jpeg_quality = 10;
    }
#endif
    cameraConfig.fb_count = psramFound() ? 2 : 1;
    cameraConfig.fb_location = psramFound() ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;
    cameraConfig.grab_mode = CAMERA_GRAB_LATEST;
    initializeCamera();
#ifndef SIGMA_CAMARA_USB
    WiFi.persistent(false);
#ifndef SIGMA_CAMARA_PRESENTACION
    WiFi.setHostname(cameraNames[cameraSlot]);
#endif
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
#ifdef SIGMA_CAMARA_PRESENTACION
    WiFi.config(
        IPAddress(192, 168, 4, cameraIpSuffix), IPAddress(192, 168, 4, 1),
        IPAddress(255, 255, 255, 0)
    );
#endif
    WiFi.begin(SSID, CAMERA_PASSWORD);
    nextProcessorFrame = millis() + cameraSlot * 400;
    nextWifiReconnect = millis() + 5000;
    Serial.printf("Camara lista. Conectando a %s...\n", SSID);
#endif
}

void loop() {
#if defined(SIGMA_CAMARA_USB) || defined(SIGMA_CAMARA_RELAY)
    if (!cameraReady && static_cast<int32_t>(millis() - nextCameraRetry) >= 0) {
        initializeCamera();
    }
    const int command = Serial.available() ? Serial.read() : -1;
    if (command == 'F' && !fastFrame) {
        Serial.print("SVF1");
        Serial.flush();
        Serial.updateBaudRate(921600);
        fastFrame = true;
        fastSince = millis();
        return;
    }
    if (cameraReady && (command == 'J' || command == 'C' || command == 'N')) {
        bool valid = true;
        if (command == 'C') {
            uint8_t points[16];
            valid = Serial.readBytes(points, sizeof(points)) == sizeof(points) &&
                northQueue.setGuides(points);
        }
        camera_fb_t* frame = esp_camera_fb_get();
        if (!frame) {
            endFastFrame();
            if (++failedFrames >= 2) {
                esp_camera_deinit();
                cameraConfig.frame_size = FRAMESIZE_QVGA;
                cameraConfig.jpeg_quality = 12;
                cameraConfig.fb_count = 1;
                cameraReady = false;
                nextCameraRetry = millis() + 500;
                failedFrames = 0;
            }
        } else {
            failedFrames = 0;
            uint32_t length = frame->len;
            const bool detect = command != 'J';
            uint8_t count = NorthQueue::unknown;
            if (detect) {
                if (!rgb) rgb = static_cast<uint8_t*>(ps_malloc(frame->width * frame->height * 3));
                const bool decoded = valid && rgb &&
                    fmt2rgb888(frame->buf, length, frame->format, rgb);
                count = northQueue.observe(decoded ? rgb : nullptr, command == 'C', millis(),
                                           frame->width, frame->height);
            }
            Serial.write(reinterpret_cast<const uint8_t*>(detect ? "SVJ2" : "SVJ1"), 4);
            Serial.write(reinterpret_cast<const uint8_t*>(&length), sizeof(length));
            if (detect) Serial.write(count);
            Serial.write(frame->buf, length);
            esp_camera_fb_return(frame);
        }
        endFastFrame();
    }
    if (fastFrame && millis() - fastSince > 900) endFastFrame();
    delay(1);
#else
    delay(1);
#endif

#ifndef SIGMA_CAMARA_USB
    const int wifiStatus = WiFi.status();
    if (wifiStatus != lastWifiStatus) {
        lastWifiStatus = wifiStatus;
        Serial.printf("WIFI estado=%d IP=%s\n", wifiStatus, WiFi.localIP().toString().c_str());
    }
    if (wifiStatus != WL_CONNECTED && static_cast<int32_t>(millis() - nextWifiReconnect) >= 0) {
        nextWifiReconnect = millis() + 5000;
        WiFi.reconnect();
    }
    if (!WiFi.isConnected()) {
#ifndef SIGMA_CAMARA_PRESENTACION
        if (announced != IPAddress()) MDNS.end();
        processorIP = IPAddress();
#endif
        announced = IPAddress();
        return;
    }
    const IPAddress ip = WiFi.localIP();
    if (ip == IPAddress()) return;
    if (ip != announced) {
#ifndef SIGMA_CAMARA_PRESENTACION
        if (announced != IPAddress()) MDNS.end();
        if (MDNS.begin(cameraNames[cameraSlot])) {
            MDNS.addService("http", "tcp", 80);
        }
#endif
        announced = ip;
        Serial.printf("CAMARA IP=%s URL=http://%s/stream\n",
                      ip.toString().c_str(), ip.toString().c_str());
    }
    if (!cameraReady) return;
    if (!server) {
        httpd_config_t config = HTTPD_DEFAULT_CONFIG();
        config.send_wait_timeout = 3;
        if (httpd_start(&server, &config) != ESP_OK) return;
        httpd_uri_t route{};
        route.uri = "/stream";
        route.method = HTTP_GET;
        route.handler = stream;
        if (httpd_register_uri_handler(server, &route) != ESP_OK) {
            httpd_stop(server);
            server = nullptr;
            return;
        }
    }
    if (cameraReady && WiFi.isConnected() &&
        static_cast<int32_t>(millis() - nextProcessorFrame) >= 0) {
        camera_fb_t* frame = esp_camera_fb_get();
        if (frame) {
            forwardFrameToProcessor(frame);
            esp_camera_fb_return(frame);
        }
    }
#endif
}
