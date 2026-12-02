#include <array>
#include <chrono>
#include <cstdio>
#include <memory>
#include <string>
#include <string_view>
#include <thread>
#include <unistd.h>

#include <cups/cups.h>
#include <cups/http.h>
#include <cups/ipp.h>
#include <cups/ppd.h>
#include <libusb-1.0/libusb.h>

namespace {

void jsonString(const char* value) {
    std::putchar('"');
    if (value) {
        for (unsigned char c : std::string_view(value)) {
            if (c == '"' || c == '\\') {
                std::putchar('\\');
                std::putchar(c);
            } else if (c < 0x20) {
                std::printf("\\u%04x", static_cast<unsigned>(c));
            } else {
                std::putchar(c);
            }
        }
    }
    std::putchar('"');
}

bool cupsListFailed(int count) {
    const auto error = cupsLastError();
    if (count < 0 || (count == 0 && error > IPP_STATUS_OK_EVENTS_COMPLETE &&
                      error != IPP_STATUS_ERROR_NOT_FOUND)) {
        std::fprintf(stderr, "CUPS: %s\n", cupsLastErrorString());
        return true;
    }
    return false;
}

int queues() {
    cups_dest_t* destinations = nullptr;
    const int count = cupsGetDests2(CUPS_HTTP_DEFAULT, &destinations);
    if (cupsListFailed(count)) {
        return 1;
    }
    std::putchar('[');
    bool first = true;
    for (int i = 0; i < count; ++i) {
        const auto& destination = destinations[i];
        if (destination.instance) {
            continue;
        }
        if (!first) std::putchar(',');
        first = false;
        std::fputs("{\"name\":", stdout);
        jsonString(destination.name);
        std::fputs(",\"model\":", stdout);
        jsonString(cupsGetOption("printer-make-and-model", destination.num_options, destination.options));
        std::putchar('}');
    }
    std::puts("]");
    cupsFreeDests(count, destinations);
    return 0;
}

int jobs(const char* queue) {
    cups_job_t* entries = nullptr;
    const int count = cupsGetJobs2(CUPS_HTTP_DEFAULT, &entries, queue, 1, CUPS_WHICHJOBS_ALL);
    if (cupsListFailed(count)) {
        return 1;
    }
    std::putchar('[');
    for (int i = 0; i < count; ++i) {
        const auto& job = entries[i];
        if (i > 0) std::putchar(',');
        std::printf("{\"id\":%d,\"title\":", job.id);
        jsonString(job.title);
        std::fputs(",\"state\":", stdout);
        jsonString(ippEnumString("job-state", job.state));
        std::printf(",\"priority\":%d,\"created\":%lld}", job.priority, static_cast<long long>(job.creation_time));
    }
    std::puts("]");
    cupsFreeJobs(count, entries);
    return 0;
}

int options(const char* queue) {
    const std::string_view name(queue);
    if (name.empty() || name.find_first_not_of(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-") != std::string_view::npos) {
        std::fputs("Invalid CUPS queue name.\n", stderr);
        return 1;
    }
    const auto freeDestination = [](cups_dest_t* destination) { cupsFreeDests(1, destination); };
    std::unique_ptr<cups_dest_t, decltype(freeDestination)> destination(
        cupsGetNamedDest(CUPS_HTTP_DEFAULT, queue, nullptr), freeDestination);
    if (!destination) {
        std::fprintf(stderr, "CUPS: %s\n", cupsLastErrorString());
        return 1;
    }
    const auto closeFile = [](std::FILE* file) { std::fclose(file); };
    std::unique_ptr<std::FILE, decltype(closeFile)> file(std::tmpfile(), closeFile);
    const std::string resource = std::string("/printers/") + queue + ".ppd";
    if (!file || cupsGetFd(CUPS_HTTP_DEFAULT, resource.c_str(), fileno(file.get())) != HTTP_STATUS_OK) {
        std::fprintf(stderr, "Could not read the PPD for %s.\n", queue);
        return 1;
    }
    std::rewind(file.get());
    // ppdOpenFd owns the duplicate. The temporary file is removed when closed.
    const int descriptor = dup(fileno(file.get()));
    if (descriptor < 0) {
        std::perror("PPD file descriptor");
        return 1;
    }
    std::unique_ptr<ppd_file_t, decltype(&ppdClose)> ppd(ppdOpenFd(descriptor), ppdClose);
    if (!ppd) {
        std::fputs("Could not parse the queue PPD.\n", stderr);
        return 1;
    }
    ppdMarkDefaults(ppd.get());
    cupsMarkOptions(ppd.get(), destination->num_options, destination->options);
    std::putchar('{');
    bool first = true;
    for (auto* option = ppdFirstOption(ppd.get()); option; option = ppdNextOption(ppd.get())) {
        if (option->ui == PPD_UI_PICKMANY) continue;
        if (!first) std::putchar(',');
        first = false;
        jsonString(option->keyword);
        std::fputs(":{\"choices\":[", stdout);
        for (int i = 0; i < option->num_choices; ++i) {
            if (i > 0) std::putchar(',');
            jsonString(option->choices[i].choice);
        }
        std::fputs("],\"selected\":", stdout);
        const auto* marked = ppdFindMarkedChoice(ppd.get(), option->keyword);
        jsonString(marked ? marked->choice : option->defchoice);
        std::putchar('}');
    }
    std::puts("}");
    return 0;
}

int usbStatus() {
    libusb_context* rawContext = nullptr;
    if (libusb_init(&rawContext) < 0) {
        std::fputs("Could not initialize USB discovery.\n", stderr);
        return 1;
    }
    std::unique_ptr<libusb_context, decltype(&libusb_exit)> context(rawContext, libusb_exit);
    libusb_device** rawDevices = nullptr;
    const auto count = libusb_get_device_list(context.get(), &rawDevices);
    if (count < 0) {
        std::fputs("Could not list USB devices.\n", stderr);
        return 1;
    }
    const auto freeDevices = [](libusb_device** devices) { libusb_free_device_list(devices, 1); };
    std::unique_ptr<libusb_device*, decltype(freeDevices)> devices(rawDevices, freeDevices);
    libusb_device* printer = nullptr;
    for (auto** device = rawDevices; *device; ++device) {
        libusb_device_descriptor descriptor{};
        if (libusb_get_device_descriptor(*device, &descriptor) == 0 &&
            descriptor.idVendor == 0x04f9 && descriptor.idProduct == 0x040f) {
            if (printer) {
                std::fputs("Connect one DCP-T310 for direct USB status.\n", stderr);
                return 1;
            }
            printer = *device;
        }
    }
    if (!printer) {
        std::fputs("Brother DCP-T310 (04f9:040f) was not found on USB.\n", stderr);
        return 1;
    }
    libusb_config_descriptor* rawConfig = nullptr;
    if (libusb_get_active_config_descriptor(printer, &rawConfig) < 0) {
        std::fputs("Could not read the active USB configuration.\n", stderr);
        return 1;
    }
    std::unique_ptr<libusb_config_descriptor, decltype(&libusb_free_config_descriptor)>
        config(rawConfig, libusb_free_config_descriptor);
    int interface = -1;
    for (unsigned i = 0; i < config->bNumInterfaces; ++i) {
        const auto& entry = config->interface[i];
        for (int alt = 0; alt < entry.num_altsetting; ++alt) {
            const auto& descriptor = entry.altsetting[alt];
            if (descriptor.bInterfaceClass == LIBUSB_CLASS_PRINTER && descriptor.bInterfaceSubClass == 1) {
                if (interface >= 0 && interface != descriptor.bInterfaceNumber) {
                    std::fputs("The USB configuration exposes multiple printer interfaces.\n", stderr);
                    return 1;
                }
                interface = descriptor.bInterfaceNumber;
            }
        }
    }
    if (interface < 0) {
        std::fputs("The DCP-T310 has no active USB printer-class interface.\n", stderr);
        return 1;
    }
    libusb_device_handle* rawHandle = nullptr;
    const int opened = libusb_open(printer, &rawHandle);
    if (opened < 0) {
        std::fprintf(stderr, "Could not open printer for USB status: %s\n", libusb_error_name(opened));
        return 1;
    }
    std::unique_ptr<libusb_device_handle, decltype(&libusb_close)> handle(rawHandle, libusb_close);
    unsigned char flags = 0;
    // USB printer class GET_PORT_STATUS. Leave interface ownership with CUPS.
    const int result = libusb_control_transfer(handle.get(), 0xa1, 1, 0, interface, &flags, 1, 1000);
    if (result != 1) {
        std::fprintf(stderr, "USB port status unavailable: %s\n",
                     result < 0 ? libusb_error_name(result) : "empty response");
        return 1;
    }
    std::printf("Paper empty: %s\nSelected: %s\nGeneric error: %s\n",
                flags & 0x20 ? "yes" : "no", flags & 0x10 ? "yes" : "no", flags & 0x08 ? "no" : "yes");
    return 0;
}

const char* explain(std::string_view reason) {
    for (auto suffix : {"-report", "-warning", "-error"}) {
        const std::string_view ending(suffix);
        if (reason.size() >= ending.size() && reason.substr(reason.size() - ending.size()) == ending) {
            reason.remove_suffix(ending.size());
            break;
        }
    }
    if (reason == "media-jam") return "Paper jam";
    if (reason == "media-empty" || reason == "media-needed") return "Load paper";
    if (reason == "door-open" || reason == "cover-open") return "Close the open cover";
    if (reason == "marker-supply-low") return "Ink or another supply is low";
    if (reason == "marker-supply-empty") return "Ink or another supply is empty";
    if (reason == "marker-waste-full") return "Waste ink container is full";
    if (reason == "offline" || reason == "connecting-to-device") return "Check the USB connection";
    return nullptr;
}

void statusJson(ipp_t* response) {
    auto* state = ippFindAttribute(response, "printer-state", IPP_TAG_ENUM);
    auto* jobs = ippFindAttribute(response, "queued-job-count", IPP_TAG_INTEGER);
    auto* message = ippFindAttribute(response, "printer-state-message", IPP_TAG_TEXT);
    auto* reasons = ippFindAttribute(response, "printer-state-reasons", IPP_TAG_KEYWORD);
    auto* levels = ippFindAttribute(response, "marker-levels", IPP_TAG_INTEGER);
    auto* names = ippFindAttribute(response, "marker-names", IPP_TAG_NAME);
    std::fputs("{\"state\":", stdout);
    jsonString(state ? ippEnumString("printer-state", ippGetInteger(state, 0)) : "unknown");
    if (jobs) std::printf(",\"queued\":%d", ippGetInteger(jobs, 0));
    else std::fputs(",\"queued\":null", stdout);
    std::fputs(",\"message\":", stdout);
    jsonString(message ? ippGetString(message, 0, nullptr) : nullptr);
    std::fputs(",\"reasons\":[", stdout);
    bool first = true;
    for (int i = 0; reasons && i < ippGetCount(reasons); ++i) {
        const char* reason = ippGetString(reasons, i, nullptr);
        if (!reason || std::string_view(reason) == "none") continue;
        if (!first) std::putchar(',');
        first = false;
        jsonString(reason);
    }
    std::fputs("],\"supplies\":[", stdout);
    for (int i = 0; levels && i < ippGetCount(levels); ++i) {
        if (i > 0) std::putchar(',');
        std::fputs("{\"name\":", stdout);
        jsonString(names && i < ippGetCount(names) ? ippGetString(names, i, nullptr) : nullptr);
        const int level = ippGetInteger(levels, i);
        if (level >= 0 && level <= 100) std::printf(",\"level\":%d}", level);
        else std::fputs(",\"level\":null}", stdout);
    }
    std::puts("]}");
}

int status(const char* queue, bool json) {
    const std::string resource = std::string("/printers/") + queue;
    char uri[HTTP_MAX_URI];
    if (httpAssembleURI(HTTP_URI_CODING_ALL, uri, sizeof(uri), "ipp", nullptr, "localhost",
                        ippPort(), resource.c_str()) != HTTP_URI_STATUS_OK) {
        std::fputs("Invalid CUPS queue name.\n", stderr);
        return 1;
    }
    constexpr std::array<const char*, 6> requested{
        "printer-state", "printer-state-message", "printer-state-reasons",
        "queued-job-count", "marker-names", "marker-levels",
    };
    ipp_t* request = ippNewRequest(IPP_OP_GET_PRINTER_ATTRIBUTES);
    if (!request) {
        std::fputs("Could not create an IPP status request.\n", stderr);
        return 1;
    }
    ippAddString(request, IPP_TAG_OPERATION, IPP_TAG_URI, "printer-uri", nullptr, uri);
    ippAddStrings(request, IPP_TAG_OPERATION, IPP_TAG_KEYWORD, "requested-attributes",
                  requested.size(), nullptr, requested.data());
    std::unique_ptr<ipp_t, decltype(&ippDelete)> response(
        cupsDoRequest(CUPS_HTTP_DEFAULT, request, "/"), ippDelete);
    if (!response || ippGetStatusCode(response.get()) > IPP_STATUS_OK_EVENTS_COMPLETE) {
        std::fprintf(stderr, "CUPS status request failed for %s: %s\n", queue, cupsLastErrorString());
        return 1;
    }
    if (json) {
        statusJson(response.get());
        return 0;
    }
    const auto find = [&response](const char* name, ipp_tag_t tag) {
        return ippFindAttribute(response.get(), name, tag);
    };
    std::printf("Queue: %s\n", queue);
    if (auto* state = find("printer-state", IPP_TAG_ENUM)) {
        std::printf("State: %s\n", ippEnumString("printer-state", ippGetInteger(state, 0)));
    }
    if (auto* jobs = find("queued-job-count", IPP_TAG_INTEGER)) {
        std::printf("Queued jobs: %d\n", ippGetInteger(jobs, 0));
    }
    if (auto* message = find("printer-state-message", IPP_TAG_TEXT)) {
        const char* value = ippGetString(message, 0, nullptr);
        if (value && *value) {
            std::printf("Message: %s\n", value);
        }
    }
    if (auto* reasons = find("printer-state-reasons", IPP_TAG_KEYWORD)) {
        for (int i = 0; i < ippGetCount(reasons); ++i) {
            const char* reason = ippGetString(reasons, i, nullptr);
            if (reason && std::string_view(reason) != "none") {
                if (const char* detail = explain(reason)) {
                    std::printf("Reason: %s (%s)\n", detail, reason);
                } else {
                    std::printf("Reason: %s\n", reason);
                }
            }
        }
    }
    if (auto* levels = find("marker-levels", IPP_TAG_INTEGER)) {
        auto* names = find("marker-names", IPP_TAG_NAME);
        for (int i = 0; i < ippGetCount(levels); ++i) {
            const char* name = names && i < ippGetCount(names) ? ippGetString(names, i, nullptr) : nullptr;
            const int level = ippGetInteger(levels, i);
            std::printf("%s %d: ", name ? name : "Supply", i + 1);
            if (level >= 0 && level <= 100) {
                std::printf("%d%%\n", level);
            } else {
                std::puts("unknown");
            }
        }
    } else {
        std::puts("Ink levels: unavailable from this queue");
    }
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--usb") {
        return usbStatus();
    }
    if (argc == 2 && std::string_view(argv[1]) == "--queues") {
        return queues();
    }
    if (argc == 3 && std::string_view(argv[1]) == "--jobs") {
        return jobs(argv[2]);
    }
    if (argc == 3 && std::string_view(argv[1]) == "--options") {
        return options(argv[2]);
    }
    const bool watch = argc == 3 && std::string_view(argv[2]) == "--watch";
    const bool json = argc == 3 && std::string_view(argv[2]) == "--json";
    if (argc != 2 && !watch && !json) {
        std::fputs("Usage: br310-status CUPS_QUEUE [--watch|--json] | --usb | --queues | --jobs CUPS_QUEUE | --options CUPS_QUEUE\n", stderr);
        return 1;
    }
    do {
        if (const int result = status(argv[1], json)) {
            return result;
        }
        if (watch) {
            std::putchar('\n');
            std::fflush(stdout);
            std::this_thread::sleep_for(std::chrono::seconds(2));
        }
    } while (watch);
    return 0;
}
