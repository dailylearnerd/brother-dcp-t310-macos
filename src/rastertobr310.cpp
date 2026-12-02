#include <algorithm>
#include <array>
#include <cerrno>
#include <csetjmp>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <memory>
#include <string_view>
#include <vector>

#include "brhbp.hpp"

#include <fcntl.h>
#include <unistd.h>
#include <cups/raster.h>
#include <jpeglib.h>

namespace {

struct Paper {
    const char* pjl;
    std::uint8_t code;
    int sheetWidth;
    int sheetHeight;
    int printableWidth;
    int printableHeight;
};

// BRJPC geometry measured on the DCP-T310 at 600 dpi.
constexpr std::array<Paper, 3> papers{{
    {"A4", 0x01, 4961, 7016, 4822, 6877},
    {"LETTER", 0x00, 5100, 6600, 4962, 6462},
    {nullptr, 0x14, 2400, 3600, 2262, 3462}
}};
constexpr unsigned jpegDpi = 600;
constexpr unsigned draftDpi = 300;
constexpr std::size_t chunkSize = 769;

using Bytes = std::vector<std::uint8_t>;

unsigned componentsFor(cups_cspace_t colorSpace) {
    switch (colorSpace) {
        case CUPS_CSPACE_RGB:
        case CUPS_CSPACE_SRGB:
            return 3;
        case CUPS_CSPACE_W:
        case CUPS_CSPACE_SW:
        case CUPS_CSPACE_K:
            return 1;
        default:
            return 0;
    }
}

bool nearSize(unsigned actual, int expected) {
    // RIPs can round the same point dimensions differently.
    return actual >= static_cast<unsigned>(expected - 2) &&
           actual <= static_cast<unsigned>(expected + 2);
}

int scaled(int pixels, bool draft) {
    return draft ? (pixels + 1) / 2 : pixels;
}

const Paper* findPaper(unsigned width, unsigned height, bool draft) {
    for (const auto& paper : papers) {
        if ((nearSize(width, scaled(paper.printableWidth, draft)) ||
             nearSize(width, scaled(paper.sheetWidth, draft))) &&
            (nearSize(height, scaled(paper.printableHeight, draft)) ||
             nearSize(height, scaled(paper.sheetHeight, draft)))) {
            return &paper;
        }
    }
    return nullptr;
}

const char* checkPage(const cups_page_header2_t& page, unsigned components, bool draft, const Paper* paper) {
    const unsigned dpi = draft ? draftDpi : jpegDpi;
    if (page.HWResolution[0] != dpi || page.HWResolution[1] != dpi) {
        return draft ? "Draft requires a 300 x 300 dpi raster." : "Normal and Photo require a 600 x 600 dpi raster.";
    }
    if (!paper || (draft && !paper->pjl)) {
        return draft ? "Draft supports A4 and Letter." : "Select A4, Letter, or Photo 4 x 6 in.";
    }
    if (page.Duplex || page.NumCopies > 1) {
        return "Use single-sided printing and let the CUPS renderer generate copies.";
    }
    if (components == 0 || page.cupsColorOrder != CUPS_ORDER_CHUNKED ||
        page.cupsBitsPerColor != 8 || page.cupsBitsPerPixel != 8 * components ||
        page.cupsBytesPerLine < page.cupsWidth * components || page.cupsBytesPerLine > 65536) {
        return "DCP-T310 requires 8-bit RGB or grayscale raster scanlines.";
    }
    return nullptr;
}

std::array<unsigned, 7> glyph(char letter) {
    switch (letter) {
        case 'A': return {14, 17, 17, 31, 17, 17, 17};
        case 'C': return {14, 17, 16, 16, 16, 17, 14};
        case 'D': return {30, 17, 17, 17, 17, 17, 30};
        case 'E': return {31, 16, 16, 30, 16, 16, 31};
        case 'F': return {31, 16, 16, 30, 16, 16, 16};
        case 'I': return {14, 4, 4, 4, 4, 4, 14};
        case 'L': return {16, 16, 16, 16, 16, 16, 31};
        case 'N': return {17, 25, 21, 19, 17, 17, 17};
        case 'O': return {14, 17, 17, 17, 17, 17, 14};
        case 'R': return {30, 17, 17, 30, 20, 18, 17};
        case 'T': return {31, 4, 4, 4, 4, 4, 4};
        default: return {};
    }
}

void markRow(std::uint8_t* rgb, int width, int height, int y, unsigned option) {
    if (option != 1 && option != 2) {
        return;
    }
    const std::string_view text = option == 1 ? "DRAFT" : "CONFIDENTIAL";
    const int count = static_cast<int>(text.size());
    const int scale = std::min(width / (count * 9), height / 60);
    const int row = y - (height - 7 * scale) / 2;
    if (row < 0 || row >= 7 * scale) {
        return;
    }
    const int left = (width - (count * 6 - 1) * scale) / 2;
    for (int letter = 0; letter < count; ++letter) {
        const auto pattern = glyph(text[letter])[row / scale];
        for (int column = 0; column < 5; ++column) {
            if (pattern & (16u >> column)) {
                const int x = left + (letter * 6 + column) * scale;
                for (int i = 3 * x; i < 3 * (x + scale); ++i) {
                    rgb[i] = static_cast<std::uint8_t>(rgb[i] * 5 / 6);
                }
            }
        }
    }
}

class RasterRows {
public:
    RasterRows(cups_raster_t* raster, const cups_page_header2_t& page, unsigned components,
               int targetWidth, int targetHeight, bool landscape)
        : raster(raster), page(page), components(components), targetWidth(targetWidth), targetHeight(targetHeight),
          width(landscape ? page.cupsHeight : page.cupsWidth),
          height(landscape ? page.cupsWidth : page.cupsHeight), input(page.cupsBytesPerLine) {}

    bool rotateLandscape() {
        rotated.resize(static_cast<std::size_t>(width) * height * components);
        const bool clockwise = page.Orientation != CUPS_ORIENT_270;
        for (int y = 0; y < width; ++y) {
            if (!readScanline()) {
                return false;
            }
            const int targetX = clockwise ? width - 1 - y : y;
            for (int x = 0; x < height; ++x) {
                const int targetY = clockwise ? x : height - 1 - x;
                std::memcpy(rotated.data() + (static_cast<std::size_t>(targetY) * width + targetX) * components,
                            input.data() + x * components, components);
            }
        }
        return true;
    }

    bool row(int y, std::uint8_t* rgb) {
        std::fill_n(rgb, targetWidth * 3, 255);
        const int sourceY = y + (height - targetHeight) / 2;
        if (sourceY < 0 || sourceY >= height) {
            markRow(rgb, targetWidth, targetHeight, y, page.cupsInteger[12]);
            return true;
        }
        const std::uint8_t* source = input.data();
        if (rotated.empty()) {
            while (rowsRead <= sourceY) {
                if (!readScanline()) {
                    return false;
                }
            }
        } else {
            source = rotated.data() + static_cast<std::size_t>(sourceY) * width * components;
        }
        const int sourceX = std::max(0, (width - targetWidth) / 2);
        const int targetX = std::max(0, (targetWidth - width) / 2);
        const int copyWidth = std::min(width, targetWidth);
        auto* target = rgb + 3 * targetX;
        if (components == 3) {
            std::memcpy(target, source + 3 * sourceX, 3 * copyWidth);
        } else {
            const bool blackInk = page.cupsColorSpace == CUPS_CSPACE_K;
            for (int x = 0; x < copyWidth; ++x) {
                const auto luminance = source[sourceX + x];
                std::fill_n(target + 3 * x, 3, blackInk ? 255 - luminance : luminance);
            }
        }
        markRow(rgb, targetWidth, targetHeight, y, page.cupsInteger[12]);
        return true;
    }

    bool finish() {
        while (rowsRead < static_cast<int>(page.cupsHeight)) {
            if (!readScanline()) {
                return false;
            }
        }
        return true;
    }

private:
    bool readScanline() {
        if (cupsRasterReadPixels(raster, input.data(), page.cupsBytesPerLine) != page.cupsBytesPerLine) {
            return false;
        }
        ++rowsRead;
        return true;
    }

    cups_raster_t* raster;
    const cups_page_header2_t& page;
    unsigned components;
    int targetWidth;
    int targetHeight;
    int width;
    int height;
    int rowsRead = 0;
    Bytes input;
    Bytes rotated;
};

struct JpegError {
    jpeg_error_mgr manager{};
    std::jmp_buf recovery;
};

void jpegFailure(j_common_ptr compressor) {
    char message[JMSG_LENGTH_MAX];
    compressor->err->format_message(compressor, message);
    std::fprintf(stderr, "ERROR: JPEG encoding: %s\n", message);
    auto* error = reinterpret_cast<JpegError*>(compressor->err);
    std::longjmp(error->recovery, 1);
}

struct JpegPage {
    jpeg_compress_struct compressor{};
    JpegError error{};
    std::FILE* stream = nullptr;
    char* data = nullptr;
    std::size_t size = 0;

    JpegPage() = default;
    JpegPage(const JpegPage&) = delete;
    JpegPage& operator=(const JpegPage&) = delete;

    ~JpegPage() {
        jpeg_destroy_compress(&compressor);
        if (stream) {
            std::fclose(stream);
        }
        std::free(data);
    }
};

bool encodePage(RasterRows& rows, const Paper& paper, JpegPage& encoded) {
    Bytes rgb(paper.printableWidth * 3);

    auto& compressor = encoded.compressor;
    compressor.err = jpeg_std_error(&encoded.error.manager);
    encoded.error.manager.error_exit = jpegFailure;
    if (setjmp(encoded.error.recovery)) {
        return false;
    }

    // Closing the stream makes its current buffer available for cleanup.
    encoded.stream = open_memstream(&encoded.data, &encoded.size);
    if (!encoded.stream) {
        return false;
    }
    jpeg_create_compress(&compressor);
    jpeg_stdio_dest(&compressor, encoded.stream);
    compressor.image_width = paper.printableWidth;
    compressor.image_height = paper.printableHeight;
    compressor.input_components = 3;
    compressor.in_color_space = JCS_RGB;
    jpeg_set_defaults(&compressor);
    jpeg_set_quality(&compressor, 75, TRUE);
    compressor.comp_info[0].h_samp_factor = 2;
    compressor.comp_info[0].v_samp_factor = 1;
    compressor.density_unit = 1;
    compressor.X_density = jpegDpi;
    compressor.Y_density = jpegDpi;
    jpeg_start_compress(&compressor, TRUE);
    constexpr unsigned char comment[] = "Compressed for Brother DCP-T310";
    jpeg_write_marker(&compressor, JPEG_COM, comment, sizeof(comment) - 1);

    for (int y = 0; y < paper.printableHeight; ++y) {
        if (!rows.row(y, rgb.data())) {
            return false;
        }
        JSAMPROW row = rgb.data();
        if (jpeg_write_scanlines(&compressor, &row, 1) != 1) {
            return false;
        }
    }

    if (!rows.finish()) {
        return false;
    }
    jpeg_finish_compress(&compressor);
    const int status = std::fclose(encoded.stream);
    encoded.stream = nullptr;
    return status == 0;
}

Bytes brotherJpeg(const JpegPage& page) {
    const auto* input = reinterpret_cast<const std::uint8_t*>(page.data);
    const std::size_t size = page.size;
    if (size < 4 || input[0] != 0xff || input[1] != 0xd8 ||
        input[size - 2] != 0xff || input[size - 1] != 0xd9) {
        return {};
    }

    Bytes output{0xff, 0xd8};
    output.reserve(size + 6);
    Bytes huffmanTables;
    bool baseline = false;
    for (std::size_t offset = 2; size - offset >= 4;) {
        const auto marker = input[offset + 1];
        const std::size_t length = (input[offset + 2] << 8) | input[offset + 3];
        if (input[offset] != 0xff || length < 2 || length + 2 > size - offset) {
            return {};
        }
        const std::size_t next = offset + 2 + length;
        switch (marker) {
            case 0xc0:  // Baseline start of frame.
                // Brother's JPEG includes an explicit zero restart interval.
                output.insert(output.end(), {0xff, 0xdd, 0, 4, 0, 0});
                baseline = true;
                output.insert(output.end(), input + offset, input + next);
                break;
            case 0xc4:  // Consolidate the Huffman tables into one marker.
                huffmanTables.insert(huffmanTables.end(), input + offset + 4, input + next);
                break;
            case 0xda: {  // Preserve the entropy-coded scan and end of image.
                const std::size_t tableLength = huffmanTables.size() + 2;
                if (!baseline || huffmanTables.empty() || tableLength > 65535) {
                    return {};
                }
                output.insert(output.end(), {0xff, 0xc4,
                    static_cast<std::uint8_t>(tableLength >> 8), static_cast<std::uint8_t>(tableLength)});
                output.insert(output.end(), huffmanTables.begin(), huffmanTables.end());
                output.insert(output.end(), input + offset, input + size);
                return output;
            }
            default:
                output.insert(output.end(), input + offset, input + next);
                break;
        }
        offset = next;
    }
    return {};
}

void writeBytes(const void* bytes, std::size_t size) {
    std::cout.write(static_cast<const char*>(bytes), static_cast<std::streamsize>(size));
}

void beginJob(const Paper& paper, bool color, bool draft) {
    if (draft) {
        std::cout << "\x1b%-12345X@PJL\r\n@PJL SET JOBTIME = \"20260101000000\"\n@PJL ENTER LANGUAGE=BRHBP\r\n";
        writeBytes("\x1b|\x01\x00\x11\x1b@", 7);
        return;
    }
    std::cout << "\x1b%-12345X@PJL \r\n@PJL JOB\r\n"
                 "@PJL SET RESOLUTION=600\r\n@PJL SET APTMODE=OFF\r\n"
                 "@PJL SET RENDERMODE=" << (color ? "COLOR" : "GRAYSCALE") << "\r\n"
                 "@PJL SET COLORADAPT=AUTO\r\n@PJL SET MEDIATYPE=REGULAR\r\n"
                 "@PJL SET SOURCETRAY=AUTO\r\n";
    if (paper.pjl) {
        std::cout << "@PJL SET PAPER=" << paper.pjl << "\r\n";
    }
    std::cout << "@PJL SET COPIES=1\r\n@PJL SET ORIENTATION=PORTRAIT\r\n"
                 "@PJL SET DUPLEX=OFF\r\n@PJL SET PRINTQUALITY=NORMAL\r\n"
                 "@PJL ENTER LANGUAGE=BRJPC\r\n";
    const std::array<char, 4608> padding{};
    writeBytes(padding.data(), padding.size());
    writeBytes("\x1b|\x02\x00\x0c\x1b@", 7);
}

void writePage(const Paper& paper, bool color, std::uint8_t quality, const Bytes& jpeg) {
    const std::uint8_t header[] = {
        0x1b, '|', 2, 0, 12,
        '4', 'Y', 0, 'R', quality, quality, 'q', 2, 2,
        'p', static_cast<std::uint8_t>(paper.printableWidth), static_cast<std::uint8_t>(paper.printableWidth >> 8),
        static_cast<std::uint8_t>(paper.printableHeight), static_cast<std::uint8_t>(paper.printableHeight >> 8),
        'I', static_cast<std::uint8_t>(color ? '1' : '0'),
        'D', 0xff, 'N', 4, 0, 'N', 5, 0, 'T', 1, 's', paper.code,
        'S', 'F', 0, 'F', 0, 'F', 0, 'F', 0, 'h', 0, 'y', 0, 'Y', 0, 0, 'X', 0, 0
    };
    writeBytes(header, sizeof(header));
    for (std::size_t offset = 0; offset < jpeg.size() && std::cout;) {
        const auto length = std::min(chunkSize, jpeg.size() - offset);
        const std::uint8_t chunk[] = {'G', static_cast<std::uint8_t>(length),
                                      static_cast<std::uint8_t>(length >> 8), 0};
        writeBytes(chunk, sizeof(chunk));
        writeBytes(jpeg.data() + offset, length);
        offset += length;
    }
    writeBytes("G\0\0\xff", 4);
}

int reportError(const char* error) {
    std::fprintf(stderr, "ERROR: %s\n", error);
    return 1;
}

int filter(int fd) {
    std::unique_ptr<cups_raster_t, decltype(&cupsRasterClose)> raster(
        cupsRasterOpen(fd, CUPS_RASTER_READ), cupsRasterClose);
    if (!raster) {
        const auto* error = cupsRasterErrorString();
        return reportError(error ? error : "Could not open CUPS raster data.");
    }

    cups_page_header2_t page{};
    const Paper* jobPaper = nullptr;
    bool jobColor = false;
    bool jobDraft = false;
    unsigned pageCount = 0;
    const char* error = nullptr;
    std::string draftError;
    while (cupsRasterReadHeader2(raster.get(), &page)) {
        const unsigned components = componentsFor(page.cupsColorSpace);
        const bool draft = page.cupsInteger[15] == 1;
        const auto* paper = findPaper(page.cupsWidth, page.cupsHeight, draft);
        const bool landscape = !paper;
        if (landscape) {
            paper = findPaper(page.cupsHeight, page.cupsWidth, draft);
        }
        error = checkPage(page, components, draft, paper);
        if (error) {
            break;
        }
        const bool color = components == 3;
        if (pageCount > 0 && (color != jobColor || paper != jobPaper || draft != jobDraft)) {
            error = "Use the same paper size, color mode, and print language for the whole job.";
            break;
        }
        const int width = draft ? scaled(paper->sheetWidth, true) : paper->printableWidth;
        const int height = draft ? scaled(paper->sheetHeight, true) : paper->printableHeight;
        RasterRows rows(raster.get(), page, components, width, height, landscape);
        if (landscape && !rows.rotateLandscape()) {
            error = "Could not read the complete landscape raster page.";
            break;
        }
        Bytes data;
        if (draft) {
            const char* profile = nullptr;
            if (color && page.cupsInteger[13] == 1) {
                profile = std::getenv("BR310_CMYK_PROFILE");
                if (!profile) {
                    profile = "/Library/Printers/DCP-T310-BRJPC/Profiles/Plain-CMYK.icc";
                }
            }
            const brhbp::Page settings{paper->code == 0, color, width, height,
                                       page.cupsInteger[14] == 70 ? 70u : 100u, profile};
            data = brhbp::encodeDraft(settings, [&rows](int y, std::uint8_t* rgb) {
                return rows.row(y, rgb);
            }, draftError);
            if (data.empty() || !rows.finish()) {
                error = draftError.empty() ? "Could not read the complete Draft raster page." : draftError.c_str();
                break;
            }
        } else {
            JpegPage encoded;
            if (!encodePage(rows, *paper, encoded)) {
                error = "Could not encode the complete raster page.";
                break;
            }
            data = brotherJpeg(encoded);
            if (data.empty()) {
                error = "Could not prepare a baseline JPEG for BRJPC.";
                break;
            }
        }
        if (pageCount == 0) {
            jobPaper = paper;
            jobColor = color;
            jobDraft = draft;
            beginJob(*paper, color, draft);
        }
        if (draft) {
            writeBytes(data.data(), data.size());
        } else {
            // A legacy queue still defaults to BRJPC Normal. Photo media uses Photo.
            const std::uint8_t quality = page.cupsInteger[15] == 3 || !paper->pjl ? 3 : 2;
            writePage(*paper, color, quality, data);
        }
        if (!std::cout.flush()) {
            error = "Could not write the print data to the CUPS backend.";
            break;
        }
        std::fprintf(stderr, "PAGE: %u 1\n", ++pageCount);
    }

    if (!error) {
        const char* rasterError = cupsRasterErrorString();
        if (rasterError && *rasterError) {
            error = rasterError;
        } else if (pageCount == 0) {
            error = "The raster job contains no readable pages.";
        }
    }
    if (pageCount > 0 && std::cout) {
        std::cout << (jobDraft ? "\x1b@\x1b%-12345X" : "\x1b@\x1b%-12345X@PJL EOJ\r\n\x1b%-12345X\r\n");
        if (!std::cout.flush() && !error) {
            error = "Could not finish the print job.";
        }
    }
    return error ? reportError(error) : 0;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 6 && argc != 7) {
        return reportError("Usage: rastertobr310 job-id user title copies options [raster-file]");
    }
    // cupsManualCopies has the RIP produce the requested sheets in the raster stream.
    const int fd = argc == 7 ? open(argv[6], O_RDONLY | O_CLOEXEC) : STDIN_FILENO;
    if (fd < 0) {
        return reportError(std::strerror(errno));
    }
    std::signal(SIGPIPE, SIG_IGN);
    const int status = filter(fd);
    if (argc == 7) {
        close(fd);
    }
    return status;
}
