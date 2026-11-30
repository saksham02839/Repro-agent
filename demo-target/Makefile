# miniparse — demo target for Repro Agent.
#
# CFLAGS/CXXFLAGS are provided by the Repro Agent C/C++ adapter (sanitizer
# flags); the `?=` defaults keep a plain `make` working without them.

CC ?= gcc
CFLAGS ?= -O0 -g
BIN := miniparse
SRCS := src/main.c src/parser.c
HDR := src/parser.h

.PHONY: all test fuzz-smoke clean

all: $(BIN)

$(BIN): $(SRCS) $(HDR)
	$(CC) $(CFLAGS) -o $@ $(SRCS) -lpthread

test: $(BIN)
	mkdir -p tests/out
	sh tests/test_parser.sh

fuzz-smoke: $(BIN)
	sh scripts/fuzz_smoke.sh

clean:
	rm -f $(BIN)
	rm -rf tests/out artifacts
