#include "video_reader.h"
#include <QScopeGuard>
#include <windows.h>
#include <mfapi.h>
#include <mferror.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <shlwapi.h>
#include <wrl/client.h>
#include <limits>

// MinGW 13 ships the import library but omits this desktop API declaration.
#ifdef __MINGW32__
extern "C" HRESULT WINAPI MFCreateMFByteStreamOnStream(IStream *, IMFByteStream **);
#endif

namespace studio {
namespace {
using Microsoft::WRL::ComPtr;
constexpr DWORD video = MF_SOURCE_READER_FIRST_VIDEO_STREAM;
constexpr qint64 ticksPerMs = 10000; // Media Foundation timestamps are in 100 ns units.

bool fail(QString *error, QString message, HRESULT hr = S_OK) {
    if (error) {
        if (FAILED(hr))
            message += QStringLiteral("（0x%1）").arg(quint32(hr), 8, 16, QLatin1Char('0'));
        *error = message;
    }
    return false;
}

struct Frame {
    ComPtr<IMFSample> sample;
    qint64 timestamp = 0;
    QSize size;
    LONG stride = 0;
};
} // namespace

struct VideoReader::Impl {
    const HRESULT com = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    const HRESULT startup =
        SUCCEEDED(com) || com == RPC_E_CHANGED_MODE ? MFStartup(MF_VERSION, MFSTARTUP_LITE) : com;
    ComPtr<IMFSourceReader> reader;
    qint64 duration = 0;
    QSize size;
    LONG stride = 0;
    bool ended = false;
    qint64 lastPosition = -1;
    Frame current, next;
    QImage scaled;

    ~Impl() {
        reset();
        reader.Reset();
        if (SUCCEEDED(startup))
            MFShutdown();
        if (SUCCEEDED(com))
            CoUninitialize();
    }

    void reset() {
        current = {};
        next = {};
        scaled = {};
        ended = false;
        lastPosition = -1;
    }

    bool format(QString *error) {
        ComPtr<IMFMediaType> type;
        HRESULT hr = reader->GetCurrentMediaType(video, &type);
        GUID subtype{};
        UINT32 width = 0, height = 0, pitch = 0;
        if (SUCCEEDED(hr))
            hr = type->GetGUID(MF_MT_SUBTYPE, &subtype);
        if (SUCCEEDED(hr))
            hr = MFGetAttributeSize(type.Get(), MF_MT_FRAME_SIZE, &width, &height);
        if (FAILED(hr) || subtype != MFVideoFormat_RGB32)
            return fail(error, "无法读取视频 RGB32 画面格式", hr);
        if (!width || !height || width > 8192 || height > 8192)
            return fail(error, "视频画面尺寸无效或超过 8192 × 8192");
        size = QSize(int(width), int(height));
        if (SUCCEEDED(type->GetUINT32(MF_MT_DEFAULT_STRIDE, &pitch)))
            stride = LONG(pitch);
        else if (FAILED(MFGetStrideForBitmapInfoHeader(subtype.Data1, width, &stride)))
            return fail(error, "无法确定视频画面的行跨度");
        return true;
    }

    bool open(const QByteArray &bytes, QString *error) {
        if (FAILED(startup))
            return fail(error, "无法启动 Windows 媒体组件，请检查媒体功能包", startup);
        if (bytes.isEmpty() || quint64(bytes.size()) > std::numeric_limits<UINT>::max())
            return fail(error, "MP4 数据为空或过大");
        // SHCreateMemStream owns its compressed copy. No temporary file and no
        // dependency on the lifetime or address of the project's byte array.
        ComPtr<IStream> memory;
        memory.Attach(
            SHCreateMemStream(reinterpret_cast<const BYTE *>(bytes.constData()), UINT(bytes.size())));
        if (!memory)
            return fail(error, "无法分配视频内存流");
        ComPtr<IMFByteStream> stream;
        HRESULT hr = MFCreateMFByteStreamOnStream(memory.Get(), &stream);
        ComPtr<IMFAttributes> options;
        if (SUCCEEDED(hr))
            hr = MFCreateAttributes(&options, 1);
        // The basic converter exposes macroblock padding (854 becomes 864)
        // on some H.264 files. Request the processor's cropped display image.
        if (SUCCEEDED(hr))
            hr = options->SetUINT32(MF_SOURCE_READER_ENABLE_ADVANCED_VIDEO_PROCESSING, TRUE);
        if (SUCCEEDED(hr))
            hr = MFCreateSourceReaderFromByteStream(stream.Get(), options.Get(), &reader);
        if (FAILED(hr))
            return fail(error, "无法打开 MP4，请检查文件是否完整、格式是否受支持", hr);

        // Explicitly disable all tracks except video, even for containers
        // carrying audio or extra embedded streams.
        hr = reader->SetStreamSelection(MF_SOURCE_READER_ALL_STREAMS, FALSE);
        if (SUCCEEDED(hr))
            hr = reader->SetStreamSelection(video, TRUE);
        if (FAILED(hr))
            return fail(error, "MP4 中没有可读的视频轨道", hr);
        ComPtr<IMFMediaType> output;
        hr = MFCreateMediaType(&output);
        if (SUCCEEDED(hr))
            hr = output->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
        if (SUCCEEDED(hr))
            hr = output->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_RGB32);
        if (SUCCEEDED(hr))
            hr = reader->SetCurrentMediaType(video, nullptr, output.Get());
        if (FAILED(hr))
            return fail(error, "视频编码不受支持或缺少解码器，请使用 H.264 MP4", hr);
        if (!format(error))
            return false;
        PROPVARIANT length{};
        hr = reader->GetPresentationAttribute(MF_SOURCE_READER_MEDIASOURCE, MF_PD_DURATION, &length);
        const auto clear = qScopeGuard([&] { PropVariantClear(&length); });
        if (FAILED(hr) || length.vt != VT_UI8 || !length.uhVal.QuadPart ||
            length.uhVal.QuadPart > quint64(std::numeric_limits<qint64>::max() - ticksPerMs))
            return fail(error, "视频时长无效", hr);
        duration = (qint64(length.uhVal.QuadPart) + ticksPerMs - 1) / ticksPerMs;
        return true;
    }

    bool seek(qint64 target, QString *error) {
        reset();
        PROPVARIANT position{};
        position.vt = VT_I8;
        position.hVal.QuadPart = target;
        const GUID timeInTicks{};
        const HRESULT hr = reader->SetCurrentPosition(timeInTicks, position);
        return SUCCEEDED(hr) || fail(error, "无法跳转到指定的视频位置", hr);
    }

    bool readNext(QString *error) {
        // A discontinuity or stream tick need not carry a displayable sample.
        for (int skip = 0; skip < 128; ++skip) {
            DWORD flags = 0;
            const HRESULT hr = reader->ReadSample(video, 0, nullptr, &flags, &next.timestamp, &next.sample);
            if (FAILED(hr) || flags & MF_SOURCE_READERF_ERROR)
                return fail(error, "视频解码失败，请检查文件完整性和 Windows 视频解码器", hr);
            if ((flags & MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED) && !format(error))
                return false;
            ended = flags & MF_SOURCE_READERF_ENDOFSTREAM;
            if (next.sample || ended) {
                next.size = size;
                next.stride = stride;
                return true;
            }
        }
        return fail(error, "视频轨道中没有可显示的连续画面");
    }

    bool advance(qint64 target, QString *error) {
        // Decode through short gaps. A long jump or loop seeks to a keyframe,
        // then presentation timestamps, rather than frame numbers, select the
        // displayed picture. Keep just one lookahead sample for variable FPS.
        if (target < lastPosition || target - lastPosition > 1000 * ticksPerMs) {
            if (!seek(target, error))
                return false;
        }
        while (!current.sample || current.timestamp < target) {
            if (!next.sample && !ended && !readNext(error))
                return false;
            if (!next.sample || (current.sample && next.timestamp > target))
                break;
            // MinGW's WRL move assignment retains the source reference.
            current = next;
            next.sample.Reset();
            scaled = {};
        }
        lastPosition = target;
        return current.sample || fail(error, "视频轨道为空或损坏，未读到画面");
    }

    QImage image(QSize fit, QString *error) {
        const QSize dest = current.size.scaled(fit, Qt::KeepAspectRatio).expandedTo({1, 1});
        if (!scaled.isNull() && scaled.size() == dest)
            return scaled;
        ComPtr<IMFMediaBuffer> buffer;
        HRESULT hr = current.sample->ConvertToContiguousBuffer(&buffer);
        // A decoded surface can have the opposite scan-line order and a
        // wider pitch than the media type's tightly packed RGB32 defaults.
        // Lock it read-only in place, avoiding a full-size conversion copy.
        ComPtr<IMF2DBuffer2> surface;
        BYTE *data = nullptr, *top = nullptr;
        LONG rowStride = current.stride;
        DWORD length = 0;
        if (SUCCEEDED(hr)) {
            if (SUCCEEDED(buffer.As(&surface)))
                hr = surface->Lock2DSize(MF2DBuffer_LockFlags_Read, &top, &rowStride, &data, &length);
            else
                hr = buffer->Lock(&data, nullptr, &length);
        }
        if (FAILED(hr)) {
            fail(error, "无法读取视频帧缓冲区", hr);
            return {};
        }
        const auto unlock = qScopeGuard([&] {
            if (surface)
                surface->Unlock2D();
            else
                buffer->Unlock();
        });
        const auto pitch = qAbs(qint64(rowStride));
        const int width = current.size.width(), height = current.size.height();
        const qint64 offset =
            surface && top && data ? (top - data) + qMin<qint64>(0, qint64(rowStride) * (height - 1)) : 0;
        if (!data || (surface && !top) || offset < 0 || pitch < width * 4 ||
            offset + pitch * height > length) {
            fail(error, "视频帧缓冲区长度不正确");
            return {};
        }
        const QImage source(static_cast<const uchar *>(data + offset), width, height, pitch,
                            QImage::Format_RGB32);
        scaled = source.scaled(dest, Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
        if (rowStride < 0)
            scaled = std::move(scaled).mirrored(false, true);
        // bits() also detaches a no-resize view before the decoder unlocks.
        // RGB32's reserved byte has no defined alpha in Media Foundation.
        auto *pixels = reinterpret_cast<QRgb *>(scaled.bits());
        if (!pixels) {
            fail(error, "无法缩放视频画面");
            return {};
        }
        for (int i = 0; i < scaled.width() * scaled.height(); ++i)
            pixels[i] |= 0xff000000u;
        return scaled;
    }
};

VideoReader::VideoReader() = default;
VideoReader::~VideoReader() = default;

bool VideoReader::open(const QByteArray &mp4, QString *error) {
    if (error)
        error->clear();
    d = std::make_unique<Impl>();
    if (d->open(mp4, error))
        return true;
    d.reset();
    return false;
}

qint64 VideoReader::durationMs() const {
    return d ? d->duration : 0;
}

QImage VideoReader::frameAt(qint64 ms, QSize fit, QString *error) {
    if (error)
        error->clear();
    if (!d || fit.isEmpty() || fit.width() > 8192 || fit.height() > 8192) {
        fail(error, d ? "视频显示尺寸无效或过大" : "请先打开 MP4 视频");
        return {};
    }
    const qint64 target = (qMax<qint64>(0, ms) % d->duration) * ticksPerMs;
    return d->advance(target, error) ? d->image(fit, error) : QImage{};
}
} // namespace studio
