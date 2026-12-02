CXX ?= c++
PYTHON ?= python3
CUPSTESTPPD ?= cupstestppd
CUPS_LIBS ?= -lcups
CXXFLAGS ?= -O2 -Wall -Wextra -Wpedantic

FILTER := build/rastertobr310
STATUS := build/br310-status
LAUNCHER := build/br310-launch
WEBKIT_BLOCKS := build/webkit-blocks.dylib
PPD := ppd/Brother-DCP-T310-BRJPC.ppd
SYSTEM := $(shell uname -s)
FILTER_DIR := /Library/Printers/DCP-T310-BRJPC
PPD_DIR := /Library/Printers/PPDs/Contents/Resources

ifeq ($(SYSTEM),Darwin)
JPEG_PREFIX ?= $(shell brew --prefix jpeg-turbo 2>/dev/null)
LCMS_PREFIX ?= $(shell brew --prefix little-cms2 2>/dev/null)
USB_PREFIX ?= $(shell brew --prefix libusb 2>/dev/null)
PLATFORM_FLAGS := -arch arm64
JPEG_CFLAGS := -I"$(JPEG_PREFIX)/include"
JPEG_LIBS ?= "$(JPEG_PREFIX)/lib/libjpeg.a"
LCMS_CFLAGS := -I"$(LCMS_PREFIX)/include"
LCMS_LIBS ?= "$(LCMS_PREFIX)/lib/liblcms2.a"
USB_CFLAGS := -isystem "$(USB_PREFIX)/include"
USB_LIBS ?= "$(USB_PREFIX)/lib/libusb-1.0.a" -framework IOKit -framework CoreFoundation -framework Security
else
JPEG_LIBS ?= -ljpeg
LCMS_LIBS ?= -llcms2
USB_LIBS ?= -lusb-1.0
endif

.PHONY: all test test-tools console app check-ppd install clean

all: $(FILTER) $(STATUS)

$(FILTER): src/rastertobr310.cpp src/brhbp.cpp src/brhbp.hpp Makefile | build
	$(CXX) $(CPPFLAGS) $(JPEG_CFLAGS) $(LCMS_CFLAGS) $(CXXFLAGS) $(PLATFORM_FLAGS) -std=c++17 $(filter %.cpp,$^) $(LDFLAGS) $(CUPS_LIBS) $(JPEG_LIBS) $(LCMS_LIBS) -o $@

build/raster-fixture: tests/raster-fixture.cpp Makefile | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(PLATFORM_FLAGS) -Wno-deprecated-declarations -std=c++17 $< $(LDFLAGS) $(CUPS_LIBS) -o $@

$(STATUS): src/br310-status.cpp Makefile | build
	$(CXX) $(CPPFLAGS) $(USB_CFLAGS) $(CXXFLAGS) $(PLATFORM_FLAGS) -Wno-deprecated-declarations -std=c++17 $< $(LDFLAGS) $(CUPS_LIBS) $(USB_LIBS) -o $@

build:
	mkdir -p $@

test: all build/raster-fixture
	$(PYTHON) tests/check-filter.py $(FILTER) build/raster-fixture $(PPD)

test-tools:
	$(PYTHON) tests/check-tools.py
	$(PYTHON) tests/check-console.py
	$(PYTHON) tests/check-usb-scan.py

console: $(STATUS)
	$(PYTHON) console/app.py --open

app: $(STATUS) | build
	@test "$(SYSTEM)" = Darwin || { echo 'Build the app on an Apple Silicon Mac.' >&2; exit 1; }
	xcrun clang -arch arm64 -mmacosx-version-min=12.0 -O2 -Wall -Wextra macos/launcher.c -o $(LAUNCHER)
	xcrun clang -arch arm64 -mmacosx-version-min=12.0 -O2 -Wall -Wextra -dynamiclib -fblocks macos/webkit-blocks.c -o $(WEBKIT_BLOCKS)
	$(PYTHON) macos/build-app.py --launcher $(LAUNCHER) --status $(STATUS) --webkit-blocks $(WEBKIT_BLOCKS)

check-ppd:
	$(CUPSTESTPPD) -I filters $(PPD)

install: all
	@test "$(SYSTEM)" = Darwin || { echo 'Installation requires macOS.' >&2; exit 1; }
	xcrun lipo -verify_arch arm64 $(FILTER)
	xcrun lipo -verify_arch arm64 $(STATUS)
	codesign --verify $(FILTER)
	codesign --verify $(STATUS)
	sudo /usr/bin/install -d -o root -g wheel -m 0755 "$(FILTER_DIR)"
	@test -d "$(PPD_DIR)" || sudo /usr/bin/install -d -o root -g wheel -m 0755 "$(PPD_DIR)"
	sudo /usr/bin/install -o root -g wheel -m 0755 $(FILTER) "$(FILTER_DIR)/rastertobr310"
	sudo /usr/bin/install -o root -g wheel -m 0755 $(STATUS) "$(FILTER_DIR)/br310-status"
	sudo /usr/bin/install -o root -g wheel -m 0644 $(PPD) "$(PPD_DIR)/$(notdir $(PPD))"

clean:
	rm -f $(FILTER) $(STATUS) $(LAUNCHER) $(WEBKIT_BLOCKS) build/raster-fixture
