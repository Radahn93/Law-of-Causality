// Where the EC parameter window is, and when it may be mapped. No kernel headers, so it is checked at compile time.
#pragma once
#include <stdint.h>

namespace nfb {
	constexpr uint8_t  LgmrReg      = 0x98;        // LPC Generic Memory Range register of the PCH LPC bridge
	constexpr uint32_t LgmrEnable   = 0x00000001;
	constexpr uint32_t LgmrAddrMask = 0xFFFF0000;
	constexpr uint32_t ExpectedBase = 0xFE410000;  // hard-coded in the NUC8 DSDT (H2RA = 0xFE410500) and in the BIOS
	constexpr uint32_t WindowOffset = 0x500;       // the EC sets HRAMW0BA = 0x50
	constexpr uint32_t WindowSize   = 0x100;       // the EC sets HRAMW0AAS = 4 (256 bytes)

	enum class Decode : uint8_t { Ok, Disabled, OtherBase };

	constexpr Decode checkLgmr(uint32_t lgmr) {
		return (lgmr & LgmrEnable) == 0 ? Decode::Disabled :
		       (lgmr & LgmrAddrMask) != ExpectedBase ? Decode::OtherBase : Decode::Ok;
	}
	constexpr uint32_t WindowPhys = ExpectedBase + WindowOffset;

	static_assert(checkLgmr(0xFE410001) == Decode::Ok, "normal NUC8 value");
	static_assert(checkLgmr(0xFE410000) == Decode::Disabled, "range switched off");
	static_assert(checkLgmr(0x00000000) == Decode::Disabled, "register empty");
	static_assert(checkLgmr(0xFE0B0001) == Decode::OtherBase, "layout of other NUC generations");
	static_assert(checkLgmr(0xFFFFFFFF) == Decode::OtherBase, "device does not answer");
	static_assert(WindowPhys == 0xFE410500 && (WindowPhys & 0xFFF) + WindowSize <= 0x1000, "stays inside one page");
}
