// Phase P2: hold the fan at a chosen duty for as long as user space keeps asking.
//
// The EC stays in its automatic mode. Both of its curves are made flat (minimum duty = target, slope = 0), so
// its own rule "at 85 °C CPU or 60 °C DIMM go straight to 75 %" keeps working even if macOS hangs.
// Every request is a lease of LeaseTicks seconds. When it is not renewed, the BIOS values go back.
//
// No kernel headers, so tests/test_control.cpp can run it against a simulated EC.
#pragma once
#include <stdint.h>

namespace nfb { namespace ctl {
	// The only four addresses in the write path, and the limits of what may be written there.
	enum class DutySlot  : uint8_t { Primary = 0x74, Secondary = 0x7A };
	enum class SlopeSlot : uint8_t { Primary = 0x76, Secondary = 0x7C };
	enum class Slope     : uint8_t { Flat = 0, Bios = 2 };
	constexpr uint8_t BiosDuty = 35;
	constexpr uint8_t MinDuty  = 35;            // the BIOS table's own minimum (574, 57A) ...
	constexpr uint8_t MaxDuty  = 75;            // ... and maximum (57E)

	constexpr uint32_t TickMs         = 1000;
	constexpr uint32_t LeaseTicks     = 10;
	constexpr uint32_t RestoreTries   = 10;
	constexpr uint32_t StallTicks     = 5;      // this long without a plausible speed: give the fan back
	constexpr uint32_t StallRpm       = 1000;
	constexpr uint32_t HighestRpm     = 6000;   // measured maximum is about 4525
	constexpr uint32_t FullSpeedTicks = 20;     // this long over the limit without full speed: give the fan back
	constexpr uint32_t FullSpeedRpm   = 4000;   // 75 % measured about 4500 RPM, reached within 10 s
	constexpr bool plausible(uint32_t rpm) { return rpm >= StallRpm && rpm <= HighestRpm; }

	// EC build this was measured on (P0 and P1, 2026-12-28), bytes 03 19, which Intel writes as 3.25,
	// and the BIOS "Balanced" table for CPU + DIMM at 570-57E.
	constexpr uint8_t EcVersion[2] = {0x03, 0x19};
	constexpr uint8_t ParamBase    = 0x70;
	constexpr uint8_t Balanced[]   = {1, 8, 1, 85, 35, 65, 2, 40, 70, 60, 35, 55, 2, 32, 75};
	constexpr uint8_t bios(uint8_t off) { return Balanced[off - ParamBase]; }
	constexpr uint8_t CpuTemp = 0x02, DimmTemp = 0x05, CpuLimit = 0x73, DimmLimit = 0x79;

	static_assert(sizeof(Balanced) == 15, "570-57E");
	static_assert(bios(uint8_t(DutySlot::Primary)) == BiosDuty && bios(uint8_t(DutySlot::Secondary)) == BiosDuty, "restore value");
	static_assert(bios(uint8_t(SlopeSlot::Primary)) == uint8_t(Slope::Bios) &&
	              bios(uint8_t(SlopeSlot::Secondary)) == uint8_t(Slope::Bios), "restore value");
	static_assert(MinDuty == BiosDuty && MaxDuty == bios(0x7E), "never outside the range the BIOS itself uses");
	static_assert(bios(CpuLimit) == 85 && bios(DimmLimit) == 60 && bios(0x72) == 1, "EC overheat limits, automatic mode");

	// Io: uint8_t read(uint8_t offset); bool openWrite(); void closeWrite();
	//     void putDuty(DutySlot, uint8_t); void putSlope(SlopeSlot, Slope);
	template <class Io> class Control {
		enum class State : uint8_t { Idle, Active, Restoring };
		Io &io;
		State state {State::Idle};
		uint8_t duty {BiosDuty}, previous {BiosDuty};
		uint32_t tries {0}, clean {0}, stalled {0}, late {0};

		// All 15 parameters are the BIOS ones, except that both minimum duties equal d and both slopes equal s.
		bool paramsAre(uint8_t d, Slope s) {
			for (uint8_t i = 0; i < sizeof(Balanced); i++) {
				uint8_t off = ParamBase + i, want = Balanced[i];
				if (off == uint8_t(DutySlot::Primary) || off == uint8_t(DutySlot::Secondary)) want = d;
				if (off == uint8_t(SlopeSlot::Primary) || off == uint8_t(SlopeSlot::Secondary)) want = uint8_t(s);
				if (io.read(off) != want)
					return false;
			}
			return true;
		}

		uint32_t rpm() { return uint32_t(io.read(8)) << 8 | io.read(9); }

		const char *refusal() {
			if (io.read(0) != EcVersion[0] || io.read(1) != EcVersion[1])
				return "EC version is not 3.25";
			if (!paramsAre(BiosDuty, Slope::Bios))
				return "fan parameters are not the BIOS Balanced table";
			return plausible(rpm()) ? nullptr : "fan speed reading is implausible";
		}

		// Take back only our own values. Anything else was put there by the BIOS and stays.
		void takeBack(SlopeSlot s) {
			if (io.read(uint8_t(s)) == uint8_t(Slope::Flat))
				io.putSlope(s, Slope::Bios);
		}
		void takeBack(DutySlot s) {
			uint8_t now = io.read(uint8_t(s));
			if (now != BiosDuty && (now == duty || now == previous))
				io.putDuty(s, BiosDuty);
		}

		// Slopes first: until the duties follow, the fan is asked to run faster, never slower. That only holds when
		// the slope has really arrived, so each duty waits until its own slope is read back.
		void putBack(SlopeSlot s, DutySlot d) {
			takeBack(s);
			if (io.read(uint8_t(s)) == uint8_t(Slope::Bios))
				takeBack(d);
		}
		bool putBack() {
			putBack(SlopeSlot::Primary, DutySlot::Primary);
			putBack(SlopeSlot::Secondary, DutySlot::Secondary);
			return paramsAre(BiosDuty, Slope::Bios);
		}

		void finish(bool ok) {
			restored = ok;
			io.closeWrite();
			state = State::Idle;
		}

		// The BIOS table, with nothing in it but BIOS values and our own.
		bool onlyOurs() {
			if (io.read(0) != EcVersion[0] || io.read(1) != EcVersion[1])
				return false;
			for (uint8_t i = 0; i < sizeof(Balanced); i++) {
				uint8_t off = ParamBase + i, now = io.read(off);
				bool isDuty  = off == uint8_t(DutySlot::Primary)  || off == uint8_t(DutySlot::Secondary);
				bool isSlope = off == uint8_t(SlopeSlot::Primary) || off == uint8_t(SlopeSlot::Secondary);
				if (now != Balanced[i] && !(isDuty && (now == duty || now == previous)) && !(isSlope && now == uint8_t(Slope::Flat)))
					return false;
			}
			return true;
		}

		// A restore that did not work (EC not answering, for example just before sleep) is tried again every tick,
		// for as long as the table is still the one we left behind. A new table from the BIOS is not touched.
		void retry() {
			if (!restored && onlyOurs() && (paramsAre(BiosDuty, Slope::Bios) || io.openWrite()))
				finish(putBack());
		}

		// Done after two good readings one tick apart, or after RestoreTries attempts.
		void restoreStep() {
			bool ok = putBack();
			clean = ok ? clean + 1 : 0;
			if (clean >= 2 || ++tries >= RestoreTries)
				finish(ok);
		}

		void restore(const char *why) {
			outcome = why;
			lease = tries = clean = 0;
			state = State::Restoring;
			restoreStep();
		}

		// Does the EC still do its part? If not, the BIOS curve is the safer choice.
		const char *guard() {
			uint32_t r = rpm();
			bool hot = io.read(CpuTemp) >= bios(CpuLimit) || io.read(DimmTemp) >= bios(DimmLimit);
			stalled = plausible(r) ? 0 : stalled + 1;
			late = hot && (r < FullSpeedRpm || !plausible(r)) ? late + 1 : 0;
			if (stalled >= StallTicks) return "fan speed reading is implausible";
			if (late >= FullSpeedTicks) return "EC did not go to full speed at its overheat limit";
			return nullptr;
		}

	public:
		const char *outcome {"never run"};
		bool restored {true};
		bool tripped {false};           // guard() fired: stay with the BIOS curve until clearTrip() or a reboot
		uint32_t sessions {0}, lease {0};

		explicit Control(Io &i) : io(i) {}
		bool busy() const { return state != State::Idle; }
		uint8_t target() const { return state == State::Active ? duty : 0; }
		const char *stateName() const {
			return state == State::Idle ? "idle" : state == State::Active ? "active" : "restoring";
		}

		// Set a duty, or renew the lease when it is unchanged. nullptr = in effect; otherwise the reason it is not.
		const char *set(uint32_t wanted) {
			if (wanted < MinDuty || wanted > MaxDuty) return "duty is outside 35-75";
			if (tripped) return "fan protection has tripped";
			if (state == State::Restoring) return "still restoring";
			bool fresh = state == State::Idle;
			if (fresh) {
				if (const char *why = refusal()) return why;
				if (!io.openWrite()) return "writable mapping failed";
				sessions++; stalled = late = 0; restored = false;
				duty = previous = BiosDuty;
				state = State::Active;
				outcome = "running";
			} else if (!paramsAre(duty, Slope::Flat)) {
				restore("parameters changed by something else");
				return outcome;
			}
			if (fresh || wanted != duty) {
				previous = duty;
				duty = uint8_t(wanted);
				io.putDuty(DutySlot::Primary, duty);
				io.putDuty(DutySlot::Secondary, duty);
				if (fresh) {
					io.putSlope(SlopeSlot::Primary, Slope::Flat);
					io.putSlope(SlopeSlot::Secondary, Slope::Flat);
				}
				if (!paramsAre(duty, Slope::Flat)) {
					restore("write did not take");
					return outcome;
				}
			}
			lease = LeaseTicks;
			return nullptr;
		}

		void clearTrip() { tripped = false; }

		// Call every TickMs, also while idle.
		void tick() {
			if (state == State::Idle) {
				retry();
			} else if (state == State::Restoring) {
				restoreStep();
			} else if (state == State::Active) {
				if (!paramsAre(duty, Slope::Flat)) restore("parameters changed by something else");
				else if (const char *why = guard()) { tripped = true; restore(why); }
				else if (--lease == 0) restore("lease expired");
			}
		}

		// Restore before returning: user request, sleep, shutdown, unload.
		void stop(const char *why) {
			if (!busy()) return;
			outcome = why;
			lease = 0;
			bool ok = false;
			for (uint32_t i = 0; i < RestoreTries && !ok; i++) ok = putBack();
			finish(ok);
		}
	};
} }
