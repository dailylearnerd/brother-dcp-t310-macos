#pragma once

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace brhbp {

struct Page {
    bool letter;
    bool color;
    int width;
    int height;
    unsigned inkPercent;
    const char* cmykProfile;
};

// Rows contain full-sheet RGB pixels at 300 dpi, including the paper margins.
using ReadRow = std::function<bool(int, std::uint8_t*)>;
std::vector<std::uint8_t> encodeDraft(const Page& page, const ReadRow& readRow, std::string& error);

}  // namespace brhbp
