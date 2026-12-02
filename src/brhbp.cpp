#include "brhbp.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <memory>

#include <lcms2.h>

// Page framing, feed positions, and drop patterns are based on the DCP-T310
// captures documented by msshhp/esp32-brother-printserver (The Unlicense).
namespace brhbp {
namespace {

using Bytes = std::vector<std::uint8_t>;
using Histogram = std::array<std::uint32_t, 4>;
constexpr int slots = 210;
constexpr int monoRows = 209;
constexpr int colorRows = 204;
constexpr int leftMargin = 35;
constexpr std::array<int, 4> planeOrder{2, 3, 1, 0};  // C, M, Y, K

constexpr auto makeDots() {
    constexpr int base[4][4] = {{0, 8, 2, 10}, {12, 4, 14, 6}, {3, 11, 1, 9}, {15, 7, 13, 5}};
    constexpr int dotOrder[4] = {0, 2, 1, 3};
    std::array<std::array<std::array<std::uint8_t, 256>, 4>, 4> result{};
    for (int y = 0; y < 4; ++y) {
        for (int x = 0; x < 4; ++x) {
            for (int ink = 0; ink < 256; ++ink) {
                for (int dot = 0; dot < 4; ++dot) {
                    if (ink > (base[y][x] * 4 + dotOrder[dot]) * 4 + 2) {
                        result[y][x][ink] |= 8 >> dot;
                    }
                }
            }
        }
    }
    return result;
}

constexpr auto dots = makeDots();

constexpr auto makeCounts() {
    std::array<Histogram, 256> result{};
    for (unsigned value = 0; value < result.size(); ++value) {
        for (int shift = 0; shift < 8; shift += 2) {
            ++result[value][(value >> shift) & 3];
        }
    }
    return result;
}

constexpr auto counts = makeCounts();

struct Line {
    Bytes packed;
    Histogram histogram{};
};

void write16(Bytes& output, unsigned value) {
    output.push_back(static_cast<std::uint8_t>(value));
    output.push_back(static_cast<std::uint8_t>(value >> 8));
}

void write32(Bytes& output, std::uint32_t value) {
    write16(output, value & 0xffff);
    write16(output, value >> 16);
}

void prepareLine(const Bytes& dots, int cells, Line& line) {
    line.packed.clear();
    line.histogram = {};
    const auto lastInk = std::find_if(dots.rbegin(), dots.rend(), [](auto value) { return value != 0; });
    if (lastInk == dots.rend()) {
        return;
    }
    const auto inkBytes = dots.size() - static_cast<std::size_t>(lastInk - dots.rbegin());
    for (std::size_t i = 0; i < std::min(inkBytes, static_cast<std::size_t>(cells / 4)); ++i) {
        const auto& count = counts[dots[i]];
        for (int level = 1; level < 4; ++level) {
            line.histogram[level] += count[level];
        }
    }
    const auto width = dots.size();
    for (std::size_t i = 0; i < width;) {
        unsigned skip = 0;
        while (i < width && dots[i] == 0 && skip < 31) {
            ++i;
            ++skip;
        }
        unsigned take = 0;
        while (i + take < width && take < 7 &&
               (dots[i + take] != 0 || (i + take + 1 < width && dots[i + take + 1] != 0))) {
            ++take;
        }
        line.packed.push_back(static_cast<std::uint8_t>((take << 5) | skip));
        line.packed.insert(line.packed.end(), dots.begin() + i, dots.begin() + i + take);
        i += take;
    }
}

std::array<unsigned, 4> inkFor(const std::uint8_t* rgb, const std::uint8_t* profiled, bool color) {
    if (!color) {
        return {255u - ((77u * rgb[0] + 150u * rgb[1] + 29u * rgb[2]) >> 8), 0, 0, 0};
    }
    if (profiled) {
        return {profiled[3], profiled[2], profiled[0], profiled[1]};
    }
    unsigned cyan = 255u - rgb[0], magenta = 255u - rgb[1], yellow = 255u - rgb[2];
    const auto gray = std::min({cyan, magenta, yellow});
    const auto black = gray * gray / 255;
    cyan -= black;
    magenta = std::min(255u, magenta - black + (cyan >> 3));
    yellow = std::min(255u, yellow - black + (magenta >> 3));
    return {black, yellow, cyan, magenta};
}

void feedTo(Bytes& output, unsigned& position, unsigned target) {
    while (position < target) {
        const unsigned step = std::min(32767u, target - position);
        output.push_back('F');
        write16(output, step);
        position += step;
    }
}

using Band = std::array<std::array<Line, 4>, slots>;

void writeBand(Bytes& output, const Band& band, int start, int cells, bool color, unsigned& position) {
    const int passCount = color ? 3 : 1;
    const int slotCount = color ? slots : monoRows;
    const int planes = color ? 4 : 1;
    constexpr int activeColor[] = {204, 207, 210};
    constexpr int activeBlack[] = {204, 206, 209};
    for (int pass = 0; pass < passCount; ++pass) {
        const auto rowForSlot = [color, pass](int plane, int slot) {
            if (!color) {
                return slot;
            }
            const int row = slot + 4 * pass - 6;
            if (row < 0 || row >= colorRows || (plane == 0 ? pass != 0 : row % 3 != pass)) {
                return -1;
            }
            return row;
        };
        feedTo(output, position, (start + (color ? 169 + 4 * pass : 175)) * 80);
        if (color) {
            output.insert(output.end(), {'D', 0});
        }
        output.insert(output.end(), {'i', 'v', 'T', '2', 1});
        for (int p = 0; p < planes; ++p) {
            const int plane = color ? planeOrder[p] : 0;
            Histogram histogram{};
            const int active = color ? (plane == 0 ? activeBlack[pass] : activeColor[pass]) : monoRows;
            histogram[0] = active * cells;
            for (int slot = 0; slot < slotCount; ++slot) {
                const int row = rowForSlot(plane, slot);
                if (row >= 0) {
                    for (int level = 1; level < 4; ++level) {
                        const auto count = band[row][plane].histogram[level];
                        histogram[level] += count;
                        histogram[0] -= count;
                    }
                }
            }
            for (int level = 0; level < 4; ++level) {
                output.insert(output.end(), {'g', static_cast<std::uint8_t>(plane), static_cast<std::uint8_t>(level)});
                write32(output, histogram[level]);
            }
        }
        for (int slot = 0; slot < slotCount; ++slot) {
            for (int p = 0; p < planes; ++p) {
                const int plane = color ? planeOrder[p] : 0;
                const int row = rowForSlot(plane, slot);
                if (row < 0 || band[row][plane].packed.empty()) {
                    output.push_back('Z');
                } else {
                    const auto& line = band[row][plane].packed;
                    output.push_back('G');
                    write16(output, static_cast<unsigned>(line.size()));
                    output.insert(output.end(), line.begin(), line.end());
                }
            }
        }
    }
}

Bytes pageHeader(bool letter, bool color) {
    Bytes header{
        0x1b, '|', 1, 0, 17,
        0x34,0x59,'C','U','P','S',0,0,0x55,0x63,0x0e,0,'P','r','i','n','t',' ','j','o','b',0,0,0,
        0,0xa0,0x52,0x02,0x01,0x49,0x30,0x4d,0x0d,0x44,0,0x4e,0x04,0,0x4e,0x05,0,0x50,0x80,0x01,0xd1,0x54,0x03,0x73,
        0x01,0x53,0x46,0,0x46,0,0x46,0,0x46,0,0x55,0x73,0x02,0,0,0x36,0x55,0x74,0x02,0,0,0x35,0x32,0x53,
        0,0x79,0,0x55,0x53,0x04,0,0x01,0x01,0,0x52,0x55,0x70,0x02,0,0,0x39,0x55,0x71,0x02,0,0,0x38,0x55,
        0x72,0x02,0,0,0x37,0x55,0x55,0x02,0,0x01,0x53,0x59,0,0,0x58,0,0,0x49,0x30
    };
    constexpr int start = 5;
    header[start + 30] = header[start + 114] = color ? '1' : '0';
    header[start + 43] = color ? 0 : 1;
    header[start + 48] = letter ? 0 : 1;
    if (color) {
        header[start + 87] = 1;
        header[start + 88] = 0x38;
    }
    return header;
}

}  // namespace

std::vector<std::uint8_t> encodeDraft(const Page& page, const ReadRow& readRow, std::string& error) {
    const int widthBytes = page.letter ? 1248 : 1216;
    const int cells = page.letter ? 4960 : 4832;
    const int rowsPerBand = page.color ? colorRows : monoRows;
    const int maxRow = page.letter ? (page.color ? 3264 : 3265) : (page.color ? 3468 : 3473);
    const unsigned totalFeed = page.letter ? (page.color ? 270400 : 275120) : (page.color ? 286960 : 291680);
    const int planes = page.color ? 4 : 1;
    const int endX = std::min(page.width - leftMargin, leftMargin + widthBytes * 2);
    std::unique_ptr<void, decltype(&cmsCloseProfile)> source(nullptr, cmsCloseProfile);
    std::unique_ptr<void, decltype(&cmsCloseProfile)> target(nullptr, cmsCloseProfile);
    std::unique_ptr<void, decltype(&cmsDeleteTransform)> profile(nullptr, cmsDeleteTransform);
    if (page.cmykProfile) {
        source.reset(cmsCreate_sRGBProfile());
        target.reset(cmsOpenProfileFromFile(page.cmykProfile, "r"));
        if (source && target && cmsGetColorSpace(target.get()) == cmsSigCmykData) {
            profile.reset(cmsCreateTransform(source.get(), TYPE_RGB_8, target.get(), TYPE_CMYK_8,
                                            INTENT_RELATIVE_COLORIMETRIC, cmsFLAGS_BLACKPOINTCOMPENSATION));
        }
        if (!profile) {
            error = "Could not load the configured CMYK output profile.";
            return {};
        }
    }

    Bytes output = pageHeader(page.letter, page.color);
    Bytes rgb(page.width * 3);
    Bytes cmyk(profile ? page.width * 4 : 0);
    std::array<Bytes, 4> lineDots;
    for (auto& plane : lineDots) {
        plane.resize(widthBytes);
    }
    Band band;
    unsigned position = 0;
    bool bandHasInk = false;
    for (int y = 0; y < page.height; ++y) {
        if (!readRow(y, rgb.data())) {
            error = "Could not read the complete Draft raster page.";
            return {};
        }
        if (y >= maxRow) {
            continue;
        }
        for (auto& plane : lineDots) {
            std::fill(plane.begin(), plane.end(), 0);
        }
        if (profile) {
            cmsDoTransform(profile.get(), rgb.data(), cmyk.data(), page.width);
        }
        if (y >= leftMargin) {
            for (int x = leftMargin; x < endX; ++x) {
                const auto* pixel = rgb.data() + 3 * x;
                if ((pixel[0] & pixel[1] & pixel[2]) == 255) {
                    continue;
                }
                const auto ink = inkFor(pixel, profile ? cmyk.data() + 4 * x : nullptr, page.color);
                const int column = x - leftMargin;
                for (int plane = 0; plane < planes; ++plane) {
                    const auto pattern = dots[y & 3][column & 3][ink[plane] * page.inkPercent / 100];
                    lineDots[plane][column / 2] |= pattern << (column % 2 == 0 ? 4 : 0);
                }
            }
        }
        const int slot = y % rowsPerBand;
        for (int plane = 0; plane < planes; ++plane) {
            prepareLine(lineDots[plane], cells, band[slot][plane]);
            bandHasInk |= !band[slot][plane].packed.empty();
        }
        if (slot == rowsPerBand - 1 || y == maxRow - 1) {
            for (int row = slot + 1; row < rowsPerBand; ++row) {
                for (int plane = 0; plane < planes; ++plane) {
                    band[row][plane].packed.clear();
                    band[row][plane].histogram = {};
                }
            }
            if (bandHasInk) {
                writeBand(output, band, y - slot, cells, page.color, position);
            }
            bandHasInk = false;
        }
    }
    feedTo(output, position, totalFeed);
    output.push_back(0x0c);
    return output;
}

}  // namespace brhbp
