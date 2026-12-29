// A simulated EC for the C++ tests.
#pragma once
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <vector>
#include "nfb_control.hpp"

static long checks = 0, failures = 0;
#define CHECK(c) do { checks++; if (!(c)) { failures++; std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)

struct FakeEc {
	uint8_t ram[256] {};
	bool mapFails = false, open = false, dead = false;
	int protect = -1;                           // writes to this offset are ignored
	int ignoreRestores = 0;                     // this many writes of BIOS values are lost
	int opens = 0;
	struct W { uint8_t off, val; };
	std::vector<W> writes;
	std::function<void()> onWrite;

	FakeEc() {
		ram[0] = 3; ram[1] = 0x19; ram[2] = 60; ram[5] = 54; setRpm(2590);
		std::memcpy(ram + 0x70, nfb::ctl::Balanced, sizeof(nfb::ctl::Balanced)); ram[0x91] = 0x54;
	}
	void setRpm(int r) { ram[8] = uint8_t(r >> 8); ram[9] = uint8_t(r); }
	uint8_t read(uint8_t o) { return dead ? 0xFF : ram[o]; }
	bool openWrite() { if (mapFails) return false; if (open) std::abort(); open = true; opens++; return true; }
	void closeWrite() { open = false; }
	void store(uint8_t o, uint8_t v, bool isBios) {
		if (!open) std::abort();                // a write outside the writable phase is a bug
		writes.push_back({o, v});
		if (dead || o == protect) return;
		if (isBios && ignoreRestores > 0) { ignoreRestores--; return; }
		ram[o] = v;
		if (onWrite) onWrite();
	}
	void putDuty(nfb::ctl::DutySlot s, uint8_t v) { store(uint8_t(s), v, v == 35); }
	void putSlope(nfb::ctl::SlopeSlot s, nfb::ctl::Slope v) { store(uint8_t(s), uint8_t(v), v == nfb::ctl::Slope::Bios); }
	bool holds(int d) const { return ram[0x74] == d && ram[0x7A] == d && ram[0x76] == 0 && ram[0x7C] == 0; }
	bool isBios() const { return !std::memcmp(ram + 0x70, nfb::ctl::Balanced, sizeof(nfb::ctl::Balanced)); }

	// What the EC firmware (0xCC54) would aim for with these temperatures.
	int target(int cpu, int dimm) const {
		if (cpu >= ram[0x73] || dimm >= ram[0x79]) return ram[0x7E];
		auto one = [&](int t, int o) { return t <= ram[o + 1] ? ram[o] : std::min((ram[o + 2] * (t - ram[o + 1]) + ram[o]) & 0xFF, int(ram[0x7E])); };
		return std::max(one(cpu, 0x74), one(dimm, 0x7A));
	}
};
