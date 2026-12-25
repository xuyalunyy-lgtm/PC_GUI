// Windows native preview: decode the MP4's video track into an LVGL 8 or 9 image.
#define NOMINMAX
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <wrl/client.h>
#include <SDL2/SDL.h>
#include "lvgl.h"
#if LVGL_VERSION_MAJOR == 9
#include "src/misc/cache/instance/lv_image_cache.h"
#endif

#include <algorithm>
#include <climits>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Microsoft::WRL::ComPtr;

void check(HRESULT hr, const char *operation) {
    if (FAILED(hr)) {
        char message[160];
        std::snprintf(message, sizeof message, "%s (HRESULT 0x%08lX)", operation, static_cast<unsigned long>(hr));
        throw std::runtime_error(message);
    }
}

struct MediaRuntime {
    HRESULT com = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    MediaRuntime() {
        if (com != RPC_E_CHANGED_MODE) check(com, "Initialize COM");
        HRESULT hr = MFStartup(MF_VERSION);
        if (FAILED(hr) && SUCCEEDED(com)) CoUninitialize();
        check(hr, "Start Media Foundation");
    }
    ~MediaRuntime() {
        MFShutdown();
        if (SUCCEEDED(com)) CoUninitialize();
    }
};

using Surface = std::unique_ptr<SDL_Surface, decltype(&SDL_FreeSurface)>;
Surface surface(int w, int h) {
    Surface result(SDL_CreateRGBSurfaceWithFormat(0, w, h, 32, SDL_PIXELFORMAT_RGB888), SDL_FreeSurface);
    if (!result) throw std::runtime_error(SDL_GetError());
    return result;
}

class Interlude {
    MediaRuntime runtime; // Released after the samples and reader.
    ComPtr<IMFSourceReader> reader;
    ComPtr<IMFSample> pending;
    bool format_changed = true, eos = false;
    UINT32 stored_w = 0, stored_h = 0;
    LONG left = 0, top = 0, stride = 0;
    Surface source{nullptr, SDL_FreeSurface}, scaled{nullptr, SDL_FreeSurface};
#if LVGL_VERSION_MAJOR == 8 && LV_COLOR_DEPTH == 16
    std::vector<uint16_t> packed;
#endif
    lv_obj_t *box, *image = nullptr;
    lv_img_dsc_t descriptor{};
    LONGLONG pts = 0, origin = 0, end_pts = 0, default_duration = 333333;
    Uint64 start = 0;
    unsigned frames = 0;

    void drop_cached_frame() {
        if (!descriptor.data) return;
#if LVGL_VERSION_MAJOR == 8
        lv_img_cache_invalidate_src(&descriptor);
#else
        lv_image_cache_drop(&descriptor);
#endif
    }

    void next_sample() {
        pending.Reset();
        while (!eos && !pending) {
            DWORD flags = 0;
            check(reader->ReadSample(MF_SOURCE_READER_FIRST_VIDEO_STREAM, 0, nullptr, &flags, &pts, &pending), "Decode MP4");
            if (flags & MF_SOURCE_READERF_ERROR) throw std::runtime_error("Video decoder failed.");
            if (flags & MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED) format_changed = true;
            eos = (flags & MF_SOURCE_READERF_ENDOFSTREAM) != 0;
        }
    }

    void configure_surface() {
        ComPtr<IMFMediaType> type;
        check(reader->GetCurrentMediaType(MF_SOURCE_READER_FIRST_VIDEO_STREAM, &type), "Read decoded format");
        check(MFGetAttributeSize(type.Get(), MF_MT_FRAME_SIZE, &stored_w, &stored_h), "Read decoded size");
        if (!stored_w || !stored_h || stored_w > INT_MAX / 4 || stored_h > INT_MAX)
            throw std::runtime_error("Invalid decoded surface size.");
        UINT32 pitch;
        if (SUCCEEDED(type->GetUINT32(MF_MT_DEFAULT_STRIDE, &pitch))) stride = static_cast<LONG>(pitch);
        else check(MFGetStrideForBitmapInfoHeader(MFVideoFormat_RGB32.Data1, stored_w, &stride), "Read RGB stride");

        // The negotiated surface may be padded (e.g. 304x176 for a 300x168 video).
        MFVideoArea area{};
        if (FAILED(type->GetBlob(MF_MT_MINIMUM_DISPLAY_APERTURE, reinterpret_cast<UINT8*>(&area), sizeof area, nullptr))) {
            area.Area = {static_cast<LONG>(stored_w), static_cast<LONG>(stored_h)};
        }
        left = area.OffsetX.value;
        top = area.OffsetY.value;
        int w = area.Area.cx, h = area.Area.cy;
        if (left < 0 || top < 0 || w < 1 || h < 1 || uint64_t(left) + w > stored_w || uint64_t(top) + h > stored_h)
            throw std::runtime_error("Invalid video display area.");
        UINT32 numerator, denominator;
        if (SUCCEEDED(MFGetAttributeRatio(type.Get(), MF_MT_FRAME_RATE, &numerator, &denominator)) && numerator && denominator)
            default_duration = 10000000LL * denominator / numerator;

        drop_cached_frame();
        source = surface(w, h);
        lv_obj_update_layout(box);
#if LVGL_VERSION_MAJOR == 8
        constexpr int width_limit = 2047, height_limit = 2047; // 11-bit dimensions.
#else
        constexpr int width_limit = UINT16_MAX / 4, height_limit = UINT16_MAX; // 16-bit byte stride.
#endif
        int max_w = std::clamp<int>(lv_obj_get_content_width(box), 1, width_limit);
        int max_h = std::clamp<int>(lv_obj_get_content_height(box), 1, height_limit);
        double scale = std::min(double(max_w) / w, double(max_h) / h);
        int out_w = std::max(1L, std::lround(w * scale)), out_h = std::max(1L, std::lround(h * scale));
        scaled.reset();
        if (out_w != w || out_h != h) scaled = surface(out_w, out_h);
        SDL_Surface *output = scaled ? scaled.get() : source.get();
#if LVGL_VERSION_MAJOR == 8
        static_assert(LV_COLOR_DEPTH == 32 || (LV_COLOR_DEPTH == 16 && !LV_COLOR_16_SWAP),
                      "LVGL 8 video requires native RGB565 or RGB32");
        descriptor.header.cf = LV_IMG_CF_TRUE_COLOR;
#else
        descriptor.header.magic = LV_IMAGE_HEADER_MAGIC;
        descriptor.header.cf = LV_COLOR_FORMAT_XRGB8888;
        descriptor.header.stride = output->pitch;
#endif
        descriptor.header.w = out_w;
        descriptor.header.h = out_h;
#if LVGL_VERSION_MAJOR == 8 && LV_COLOR_DEPTH == 16
        // v8 true-color descriptors have no stride. Keep odd-width rows tightly packed.
        packed.resize(size_t(output->w) * output->h);
        descriptor.data = reinterpret_cast<const uint8_t *>(packed.data());
        descriptor.data_size = static_cast<uint32_t>(packed.size() * sizeof(uint16_t));
#else
        descriptor.data = static_cast<const uint8_t *>(output->pixels);
        descriptor.data_size = static_cast<uint32_t>(output->pitch) * out_h;
#endif
        if (!image) {
            image = lv_img_create(box);
            if (!image) throw std::runtime_error("Cannot create the video image.");
            lv_obj_add_flag(image, LV_OBJ_FLAG_FLOATING);
            lv_obj_clear_flag(image, LV_OBJ_FLAG_CLICKABLE);
        }
        lv_img_set_src(image, &descriptor);
        lv_obj_center(image);
        format_changed = false;
    }

    void present() {
        if (format_changed) configure_surface();
        ComPtr<IMFMediaBuffer> buffer;
        check(pending->ConvertToContiguousBuffer(&buffer), "Read decoded pixels");
        ComPtr<IMF2DBuffer> plane;
        BYTE *row = nullptr;
        LONG pitch = stride;
        bool mapped_2d = SUCCEEDED(buffer.As(&plane));
        DWORD length = 0;
        if (mapped_2d) check(plane->Lock2D(&row, &pitch), "Map 2D surface");
        else check(buffer->Lock(&row, nullptr, &length), "Map RGB buffer");
        uint64_t row_bytes = std::abs(static_cast<long long>(pitch));
        HRESULT copied = E_INVALIDARG;
        if (row_bytes >= stored_w * 4 && (mapped_2d || (stored_h - 1) * row_bytes + stored_w * 4 <= length)) {
            if (!mapped_2d && pitch < 0) row += (stored_h - 1) * row_bytes;
            row += ptrdiff_t(top) * pitch + ptrdiff_t(left) * 4;
            copied = MFCopyImage(static_cast<BYTE *>(source->pixels), source->pitch, row, pitch, source->w * 4, source->h);
        }
        if (mapped_2d) plane->Unlock2D();
        else buffer->Unlock();
        check(copied, "Copy visible video frame");
        if (scaled && SDL_SoftStretchLinear(source.get(), nullptr, scaled.get(), nullptr) != 0)
            throw std::runtime_error(SDL_GetError());
#if LVGL_VERSION_MAJOR == 8 && LV_COLOR_DEPTH == 16
        SDL_Surface *output = scaled ? scaled.get() : source.get();
        if (SDL_ConvertPixels(output->w, output->h, SDL_PIXELFORMAT_RGB888, output->pixels, output->pitch,
                              SDL_PIXELFORMAT_RGB565, packed.data(), output->w * 2) != 0)
            throw std::runtime_error(SDL_GetError());
#endif
        lv_obj_invalidate(image);
        lv_refr_now(nullptr); // Do not quantize a 60 Hz clip to LVGL's default refresh period.
        ++frames;
    }

public:
    Interlude(lv_obj_t *parent, const char *file) : box(parent) {
        ComPtr<IMFAttributes> options;
        check(MFCreateAttributes(&options, 1), "Create decoder options");
        check(options->SetUINT32(MF_SOURCE_READER_ENABLE_VIDEO_PROCESSING, TRUE), "Enable RGB conversion");
        check(MFCreateSourceReaderFromURL(std::filesystem::u8path(file).c_str(), options.Get(), &reader), "Open MP4");
        check(reader->SetStreamSelection(MF_SOURCE_READER_ALL_STREAMS, FALSE), "Deselect streams");
        check(reader->SetStreamSelection(MF_SOURCE_READER_FIRST_VIDEO_STREAM, TRUE), "Select video");
        ComPtr<IMFMediaType> type;
        check(MFCreateMediaType(&type), "Create output type");
        check(type->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video), "Select video");
        check(type->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_RGB32), "Select RGB32");
        check(reader->SetCurrentMediaType(MF_SOURCE_READER_FIRST_VIDEO_STREAM, nullptr, type.Get()), "Set RGB32 output");
        next_sample();
        if (!pending) throw std::runtime_error("No video frames in this MP4.");
        origin = pts;
        start = SDL_GetPerformanceCounter();
    }
    ~Interlude() {
        if (image) lv_obj_del(image);
        if (box) drop_cached_frame();
    }
    void box_deleted() {
        // The children are destroyed by LVGL. Release cached references here,
        // while its cache still exists even if the entire display is closing.
        drop_cached_frame();
        image = nullptr;
        box = nullptr;
    }

    bool tick(uint32_t &delay_ms) {
        if (!reader) return false;
        double elapsed = double(SDL_GetPerformanceCounter() - start) * 10000000.0 / SDL_GetPerformanceFrequency();
        if (!pending && elapsed >= end_pts - origin) {
            // A page with no back history keeps the last image, not the decoder.
            reader.Reset();
            if (scaled) source.reset();
            std::fprintf(stderr, "MP4 end: frames=%u elapsed_ms=%.2f\n", frames, elapsed / 10000.);
            std::fflush(stderr);
            return true;
        }
        if (pending && elapsed >= pts - origin) {
            present();
            LONGLONG duration;
            if (FAILED(pending->GetSampleDuration(&duration)) || duration <= 0) duration = default_duration;
            end_pts = pts + duration;
            next_sample();
        }
        delay_ms = std::min<uint32_t>(delay_ms, 1);
        return false;
    }
};

lv_obj_t *active_box = nullptr;
std::unique_ptr<Interlude> playing;

void box_deleted(lv_event_t *) {
    active_box = nullptr;
    if (playing) playing->box_deleted();
}
} // namespace

extern "C" bool ui_video_tick(lv_obj_t *box, const char *file, uint32_t *delay_ms) {
    try {
        if (!box || active_box != box) {
            if (active_box) lv_obj_remove_event_cb(active_box, box_deleted);
            playing.reset();
            active_box = box;
            if (!box) return false;
            lv_obj_add_event_cb(box, box_deleted, LV_EVENT_DELETE, nullptr);
            playing = std::make_unique<Interlude>(box, file);
        }
        return playing && playing->tick(*delay_ms);
    } catch (const std::exception &error) {
        playing.reset();
        SDL_ShowSimpleMessageBox(SDL_MESSAGEBOX_ERROR, "无法播放 MP4", (std::string(file) + "\n" + error.what()).c_str(),
                                 SDL_GetMouseFocus());
        return true;
    }
}
