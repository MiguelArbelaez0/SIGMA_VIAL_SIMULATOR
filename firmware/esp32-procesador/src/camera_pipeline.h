#pragma once

#include <Arduino.h>
#include <cstring>
#include <memory>
#include <new>
#include <WiFi.h>
#include <img_converters.h>

class CameraPipeline {
public:
    static constexpr uint8_t cameraCount = 4;
    static constexpr uint8_t unknown = 255;

    void begin() {
        server.begin();
        server.setNoDelay(true);
    }

    void requestCalibration() {
        for (auto& camera : cameras) camera.calibrateNext = true;
    }

    bool counts(uint8_t result[cameraCount]) const {
        const uint32_t now = millis();
        for (uint8_t i = 0; i < cameraCount; ++i) {
            const auto& camera = cameras[i];
            if (!camera.ready || camera.count == unknown || now - camera.lastFrame > 3500) return false;
            result[i] = camera.count;
        }
        return true;
    }

    void diagnostics(Print& output) const {
        const uint32_t now = millis();
        output.printf(
            "CAMARAS N=%s(%u,rx%lu) S=%s(%u,rx%lu) E=%s(%u,rx%lu) O=%s(%u,rx%lu)\n",
            fresh(0, now) ? "OK" : "--", static_cast<unsigned>(cameras[0].count),
            static_cast<unsigned long>(cameras[0].receivedFrames),
            fresh(1, now) ? "OK" : "--", static_cast<unsigned>(cameras[1].count),
            static_cast<unsigned long>(cameras[1].receivedFrames),
            fresh(2, now) ? "OK" : "--", static_cast<unsigned>(cameras[2].count),
            static_cast<unsigned long>(cameras[2].receivedFrames),
            fresh(3, now) ? "OK" : "--", static_cast<unsigned>(cameras[3].count),
            static_cast<unsigned long>(cameras[3].receivedFrames));
    }

    void poll() {
        if (!client || !client.connected()) {
            client.stop();
            client = server.accept();
            if (!client) return;
            client.setTimeout(100);
            headerUsed = 0;
            payloadUsed = 0;
            expected = 0;
            started = millis();
        }

        while (client.available()) {
            if (headerUsed < sizeof(header)) {
                header[headerUsed++] = static_cast<uint8_t>(client.read());
                if (headerUsed < sizeof(header)) continue;
                if (memcmp(header, "SVI1", 4) != 0 || header[4] >= cameraCount) {
                    client.stop();
                    return;
                }
                activeCamera = header[4];
                imageWidth = static_cast<uint16_t>(header[5]) |
                    (static_cast<uint16_t>(header[6]) << 8);
                imageHeight = static_cast<uint16_t>(header[7]) |
                    (static_cast<uint16_t>(header[8]) << 8);
                expected = static_cast<uint32_t>(header[9]) |
                    (static_cast<uint32_t>(header[10]) << 8) |
                    (static_cast<uint32_t>(header[11]) << 16) |
                    (static_cast<uint32_t>(header[12]) << 24);
                if ((imageWidth != 320 && imageWidth != 640) ||
                    (imageHeight != 240 && imageHeight != 480) ||
                    expected == 0 || expected > sizeof(jpeg)) {
                    client.stop();
                    return;
                }
            } else {
                const size_t remaining = expected - payloadUsed;
                const size_t available = static_cast<size_t>(client.available());
                const size_t chunk = min(remaining, available);
                const int received = client.read(jpeg + payloadUsed, chunk);
                if (received <= 0) break;
                payloadUsed += static_cast<size_t>(received);
                if (payloadUsed == expected) {
                    processImage(activeCamera, jpeg, expected);
                    client.stop();
                    return;
                }
            }
        }

        if (millis() - started > 1500) client.stop();
    }

private:
    struct Track {
        int8_t first = -1;
        int8_t last = -1;
        uint32_t since = 0;
    };
    struct CameraState {
        uint8_t background[2][44]{};
        Track tracks[2][24]{};
        uint8_t sizes[2]{};
        uint8_t count = unknown;
        uint32_t lastFrame = 0;
        uint32_t receivedFrames = 0;
        bool ready = false;
        bool calibrateNext = true;
    };

    WiFiServer server{5051};
    WiFiClient client;
    uint8_t jpeg[64 * 1024]{};
    static constexpr size_t pixelBytes = 80 * 60 * 2;
    std::unique_ptr<uint8_t[]> pixels;
    uint8_t header[13]{};
    CameraState cameras[cameraCount]{};
    uint8_t activeCamera = 0;
    size_t headerUsed = 0;
    size_t payloadUsed = 0;
    uint32_t expected = 0;
    uint32_t started = 0;
    uint16_t imageWidth = 0;
    uint16_t imageHeight = 0;

    bool fresh(uint8_t index, uint32_t now) const {
        const CameraState& camera = cameras[index];
        return camera.ready && camera.count != unknown && now - camera.lastFrame <= 3500;
    }

    static uint8_t gray(const uint8_t* pixel) {
        const uint16_t value = static_cast<uint16_t>(pixel[0] << 8) | pixel[1];
        const uint8_t red = static_cast<uint8_t>(((value >> 11) & 0x1f) * 255 / 31);
        const uint8_t green = static_cast<uint8_t>(((value >> 5) & 0x3f) * 255 / 63);
        const uint8_t blue = static_cast<uint8_t>((value & 0x1f) * 255 / 31);
        return static_cast<uint8_t>((red + 2 * green + blue) / 4);
    }

    uint8_t sample(uint8_t lane, uint8_t row) const {
        const uint8_t x = lane == 0 ? 28 : 52;
        const uint8_t y = static_cast<uint8_t>(8 + row);
        const size_t offset = (static_cast<size_t>(y) * 80 + x) * 2;
        return static_cast<uint8_t>(
            (gray(pixels.get() + offset - 2) + gray(pixels.get() + offset) +
             gray(pixels.get() + offset + 2)) / 3
        );
    }

    void processImage(uint8_t index, const uint8_t* data, size_t length) {
        CameraState& camera = cameras[index];
        ++camera.receivedFrames;
        if (!pixels) {
            pixels.reset(new (std::nothrow) uint8_t[pixelBytes]);
            if (!pixels) {
                camera.ready = false;
                camera.count = unknown;
                return;
            }
        }
        esp_jpeg_image_cfg_t config{};
        config.indata = const_cast<uint8_t*>(data);
        config.indata_size = length;
        config.outbuf = pixels.get();
        config.outbuf_size = pixelBytes;
        config.out_format = JPEG_IMAGE_FORMAT_RGB565;
        config.out_scale = imageWidth == 640 ? JPEG_IMAGE_SCALE_1_8 : JPEG_IMAGE_SCALE_1_4;
        esp_jpeg_image_output_t image{};
        if (esp_jpeg_decode(&config, &image) != ESP_OK || image.width != 80 || image.height != 60 ||
            image.width != imageWidth / (imageWidth == 640 ? 8 : 4) ||
            image.height != imageHeight / (imageHeight == 480 ? 8 : 4)) {
            camera.ready = false;
            camera.count = unknown;
            return;
        }

        camera.lastFrame = millis();
        if (camera.calibrateNext || !camera.ready) {
            for (uint8_t lane = 0; lane < 2; ++lane)
                for (uint8_t row = 0; row < 44; ++row)
                    camera.background[lane][row] = sample(lane, row);
            camera.sizes[0] = camera.sizes[1] = 0;
            camera.count = unknown;
            camera.ready = true;
            camera.calibrateNext = false;
            return;
        }

        uint8_t total = 0;
        for (uint8_t lane = 0; lane < 2; ++lane) {
            Track next[24]{};
            bool used[24]{};
            uint8_t found = 0;
            int startRow = -1;
            int lastRow = -1;
            for (int row = 0; row <= 44; ++row) {
                const bool occupied = row < 44 &&
                    abs(static_cast<int>(sample(lane, row)) - camera.background[lane][row]) > 38;
                if (occupied) {
                    if (startRow < 0) startRow = row;
                    lastRow = row;
                } else if (startRow >= 0) {
                    if (lastRow - startRow >= 1 && found < 24) {
                        Track current{static_cast<int8_t>(startRow), static_cast<int8_t>(lastRow), millis()};
                        for (uint8_t i = 0; i < camera.sizes[lane]; ++i) {
                            const Track& previous = camera.tracks[lane][i];
                            if (!used[i] && abs(previous.first - startRow) <= 2 &&
                                abs(previous.last - lastRow) <= 2) {
                                current = previous;
                                used[i] = true;
                                break;
                            }
                        }
                        next[found++] = current;
                        if (millis() - current.since >= 700) ++total;
                    }
                    startRow = -1;
                }
            }
            memcpy(camera.tracks[lane], next, found * sizeof(Track));
            camera.sizes[lane] = found;
        }
        camera.count = total;
    }
};
