// Phase P3: Apple's fan keys (F0Md, F0Tg, "FS! ") as a second way to ask for a duty.
//
// Fan apps write each key once and never renew it, and VirtualSMC may call the key handlers with a spin lock
// held. So the handlers only leave a note in a Mailbox (one atomic word), and the driver's one-second timer
// acts on it through the Broker. No kernel headers: tests/test_smc.cpp runs all of this against a simulated EC.
#pragma once
#include <stdint.h>
#include "nfb_control.hpp"

namespace nfb { namespace smc {
	// Measured on this machine: P2 calibration of 2026-12-28, mean of the upward and the downward run.
	struct Point { uint8_t duty; uint16_t rpm; };
	constexpr Point Curve[] = {{35, 2570}, {40, 2890}, {45, 3150}, {50, 3410}, {55, 3645}, {60, 3875}, {65, 4080}, {70, 4305}, {75, 4500}};
	constexpr uint32_t Points = sizeof(Curve) / sizeof(Curve[0]);
	constexpr uint16_t MinRpm = Curve[0].rpm, MaxRpm = Curve[Points - 1].rpm;

	constexpr bool curveRises() {
		for (uint32_t i = 1; i < Points; i++)
			if (Curve[i].duty <= Curve[i - 1].duty || Curve[i].rpm <= Curve[i - 1].rpm) return false;
		return true;
	}
	static_assert(curveRises(), "needed by the interpolation");
	static_assert(Curve[0].duty == ctl::MinDuty && Curve[Points - 1].duty == ctl::MaxDuty, "covers exactly the allowed range");

	constexpr uint16_t clampRpm(uint32_t rpm) { return uint16_t(rpm < MinRpm ? MinRpm : rpm > MaxRpm ? MaxRpm : rpm); }

	constexpr uint8_t dutyFor(uint32_t wanted) {         // nearest duty; out-of-range speeds give the nearest end
		uint32_t rpm = clampRpm(wanted), i = 1;
		while (i < Points - 1 && rpm > Curve[i].rpm) i++;
		Point a = Curve[i - 1], b = Curve[i];
		uint32_t span = b.rpm - a.rpm;
		return uint8_t(a.duty + ((rpm - a.rpm) * (b.duty - a.duty) + span / 2) / span);
	}
	constexpr uint16_t rpmFor(uint8_t duty) {
		uint32_t d = duty < ctl::MinDuty ? ctl::MinDuty : duty > ctl::MaxDuty ? ctl::MaxDuty : duty, i = 1;
		while (i < Points - 1 && d > Curve[i].duty) i++;
		Point a = Curve[i - 1], b = Curve[i];
		return uint16_t(a.rpm + (d - a.duty) * (b.rpm - a.rpm) / (b.duty - a.duty));
	}
	constexpr bool roundTrips() {
		for (uint8_t d = ctl::MinDuty; d <= ctl::MaxDuty; d++) if (dutyFor(rpmFor(d)) != d) return false;
		return true;
	}
	static_assert(roundTrips(), "duty -> RPM -> duty");
	static_assert(dutyFor(0) == 35 && dutyFor(0xFFFFFFFF) == 75, "never outside the range");

	// SMC "fpe2": big-endian, two fraction bits.
	constexpr uint16_t fromFpe2(const uint8_t *b) { return uint16_t((b[0] << 8 | b[1]) >> 2); }
	inline void toFpe2(uint16_t rpm, uint8_t *b) { b[0] = uint8_t(rpm >> 6); b[1] = uint8_t(rpm << 2); }

	struct Request { uint32_t raw; bool manual, written; uint16_t rpm; };

	// What the key handlers share with the timer. Lock-free: safe with spin locks held and interrupts off.
	class Mailbox {
		static constexpr uint32_t Manual = 1u << 31, Written = 1u << 30, CountOne = 1u << 16, CountMask = 0x3FFFu << 16, RpmMask = 0xFFFF;
		uint32_t state {0};                              // manual | target written | change counter | target RPM
		uint32_t shown {MinRpm};                         // what F0Tg reads while no target is set

		// edit(old) gives the new flags and target. Counts the change, so that drop() can tell whether something newer arrived.
		template <class F> void change(F edit) {
			uint32_t old = __atomic_load_n(&state, __ATOMIC_RELAXED), next;
			do {
				next = (edit(old) & ~CountMask) | ((old + CountOne) & CountMask);
			} while (!__atomic_compare_exchange_n(&state, &old, next, false, __ATOMIC_ACQ_REL, __ATOMIC_RELAXED));
		}

	public:
		void setManual(bool on) { change([on](uint32_t s) { return on ? s | Manual : 0; }); }
		// 0 depends on the mode. Manual: "as slow as possible" (the idle part of a FanBar curve), which is 35 % here.
		// Automatic: "no target" (FanBar writes it right after it has given the fan back).
		void setTarget(uint32_t rpm) {
			change([rpm](uint32_t s) {
				uint32_t mode = s & Manual;
				return rpm || mode ? mode | Written | clampRpm(rpm) : 0;
			});
		}
		void clear() { setManual(false); }

		Request load() const {
			uint32_t s = __atomic_load_n(&state, __ATOMIC_ACQUIRE);
			return {s, (s & Manual) != 0, (s & Written) != 0, uint16_t(s & RpmMask)};
		}
		// Back to automatic, unless something was written since r was loaded.
		bool drop(const Request &r) {
			uint32_t old = r.raw;
			return __atomic_compare_exchange_n(&state, &old, (r.raw + CountOne) & CountMask, false, __ATOMIC_ACQ_REL, __ATOMIC_RELAXED);
		}

		void show(uint32_t rpm) { __atomic_store_n(&shown, uint32_t(clampRpm(rpm)), __ATOMIC_RELAXED); }
		bool manual() const { return load().manual; }
		uint16_t target() const {                        // F0Tg: never 0, some apps take 0 for "key missing"
			Request r = load();
			return r.written ? r.rpm : uint16_t(__atomic_load_n(&shown, __ATOMIC_RELAXED));
		}
	};

	// Decides once per second who controls the fan: the SMC keys, the fanctl lease, or the BIOS.
	template <class Control> class Broker {
		Control &ctl;
		Mailbox &box;
		bool ours {false};                               // the duty in effect was asked for through the keys
		uint8_t hold {0};                                // manual without a target: keep the speed found at that moment
		uint32_t failures {0}, good {0};

		void forget() { ours = false; hold = 0; failures = good = 0; }

	public:
		static constexpr uint32_t Patience = 20;         // failed attempts before the keys go back to automatic
		static constexpr uint32_t Settled  = 60;         // good seconds after which earlier failures no longer count
		const char *refused {nullptr};

		Broker(Control &c, Mailbox &b) : ctl(c), box(b) {}
		bool bySmc() const { return ours; }

		// Call every second, also while idle.
		void tick(uint32_t rpm, bool sleeping) {
			Request r = box.load();
			if (sleeping) return;                        // down() has already restored; a new request waits
			if (ctl.tripped) {
				if (r.manual) { refused = ctl.outcome; box.drop(r); }
			} else if (r.manual) {
				if (r.written) hold = 0;
				else if (!hold) hold = dutyFor(rpm);
				if (const char *why = ctl.set(r.written ? dutyFor(r.rpm) : hold)) {
					refused = why; good = 0;
					if (++failures >= Patience && box.drop(r)) failures = 0;
				} else {
					ours = true; refused = nullptr;
					if (++good >= Settled) failures = 0;
				}
			}
			if (ours && !box.manual()) {
				ctl.stop("SMC keys are back to automatic");
				forget();
			}
			ctl.tick();
			if (ctl.tripped && ours) {
				refused = ctl.outcome;
				box.clear(); forget();
			}
			if (!box.manual()) hold = 0;
			box.show(hold ? rpmFor(hold) : rpm);
		}

		// The fanctl way in: a lease, only while the keys are automatic.
		const char *lease(uint32_t duty) {
			return box.manual() ? "controlled through the SMC keys" : ctl.set(duty);
		}

		// fanctl has finished: only its own lease ends. What a fan app has asked for meanwhile stays in effect,
		// a tripped protection stays tripped, and a restore already under way keeps its reason.
		void endLease() { if (!ours && ctl.target()) ctl.stop("released by user"); }

		// fanctl auto: everything back to the BIOS, and a tripped protection is acknowledged. The count tells a
		// fanctl that is still running that it must not renew.
		uint32_t resets {0};
		void reset() { resets++; box.clear(); forget(); refused = nullptr; ctl.stop("released by user"); ctl.clearTrip(); }

		// Sleep, shutdown, unload: restore before returning, and wake up in automatic mode.
		void down(const char *why) { box.clear(); forget(); ctl.stop(why); }
	};
} }
