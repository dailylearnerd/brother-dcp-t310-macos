#include <algorithm>
#include <cstdio>
#include <string_view>
#include <vector>

#include <unistd.h>
#include <cups/ppd.h>
#include <cups/raster.h>

int main(int argc, char** argv) {
    if (argc != 3) {
        std::fputs("Usage: raster-fixture ppd mode\n", stderr);
        return 1;
    }
    const std::string_view mode(argv[2]);
    const bool fullGrayscale = mode == "full-grayscale";
    const bool draft = mode.substr(0, 5) == "draft";
    auto* ppd = ppdOpenFile(argv[1]);
    if (!ppd) {
        std::fputs("Could not open fixture PPD.\n", stderr);
        return 1;
    }
    ppdMarkDefaults(ppd);
    if (fullGrayscale || mode == "draft-gray") {
        ppdMarkOption(ppd, "ColorModel", "Gray");
    }
    if (mode == "letter" || mode == "draft-letter") {
        ppdMarkOption(ppd, "PageSize", "Letter");
    } else if (mode == "photo-paper") {
        ppdMarkOption(ppd, "PageSize", "4x6");
    }
    if (mode == "photo") {
        ppdMarkOption(ppd, "cupsPrintQuality", "High");
    }
    if (draft) {
        ppdMarkOption(ppd, "cupsPrintQuality", "Draft");
    }
    if (mode == "draft-ink-save") {
        ppdMarkOption(ppd, "BR310Ink", "Save");
    } else if (mode == "draft-icc") {
        ppdMarkOption(ppd, "BR310Profile", "InstalledICC");
    }
    if (mode == "watermarked") {
        ppdMarkOption(ppd, "BR310Watermark", "Confidential");
    }
    cups_page_header2_t page{};
    const int status = cupsRasterInterpretPPD(&page, ppd, 0, nullptr, nullptr);
    ppdClose(ppd);
    if (status != 0) {
        std::fputs("Could not apply the selected PPD options.\n", stderr);
        return 1;
    }
    if (fullGrayscale) {
        page.cupsWidth = 4961;
        page.cupsHeight = 7016;
        page.cupsBytesPerLine = page.cupsWidth;
    }
    if (mode == "wrong-dpi") {
        page.HWResolution[0] /= 2;
    } else if (mode == "hardware-copies") {
        page.NumCopies = 2;
    } else if (mode == "landscape") {
        std::swap(page.cupsWidth, page.cupsHeight);
        page.cupsBytesPerLine = page.cupsWidth * page.cupsBitsPerPixel / 8;
        page.Orientation = CUPS_ORIENT_90;
    }

    auto* raster = cupsRasterOpen(STDOUT_FILENO, CUPS_RASTER_WRITE_COMPRESSED);
    if (!raster) {
        return 1;
    }
    const unsigned pages = mode == "two-pages" ? 2 : 1;
    const unsigned rows = mode == "truncated" || mode == "draft-truncated" ? page.cupsHeight / 2 : page.cupsHeight;
    std::vector<unsigned char> line(page.cupsBytesPerLine, 255);
    bool ok = true;
    for (unsigned sheet = 0; ok && sheet < pages; ++sheet) {
        ok = cupsRasterWriteHeader2(raster, &page) != 0;
        for (unsigned y = 0; ok && y < rows; ++y) {
            std::fill(line.begin(), line.end(), 255);
            if (fullGrayscale) {
                if (y < 40 || y >= page.cupsHeight - 40) {
                    std::fill(line.begin(), line.end(), 0);
                } else {
                    std::fill_n(line.begin(), 40, 0);
                    std::fill_n(line.end() - 40, 40, 0);
                    if (y >= 300 && y < 900) {
                        std::fill_n(line.begin() + 300, 600, 48);
                    }
                }
            } else if (y >= 200 && y < 800) {
                if (page.cupsBitsPerPixel == 8) {
                    std::fill_n(line.begin() + 200, 600, 48);
                } else {
                    for (unsigned x = 200; x < 800; ++x) {
                        line[3 * x] = sheet == 0 ? 30 : 170;
                        line[3 * x + 1] = 115;
                        line[3 * x + 2] = 200;
                    }
                }
            }
            ok = cupsRasterWritePixels(raster, line.data(), page.cupsBytesPerLine) == page.cupsBytesPerLine;
        }
    }
    cupsRasterClose(raster);
    return ok ? 0 : 1;
}
