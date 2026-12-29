// Runs the SMC key logic (nfb_smc.hpp) together with the control logic against a simulated EC.
#include <atomic>
#include <thread>
#include "fake_ec.hpp"
#include "nfb_smc.hpp"
using namespace nfb;
using namespace nfb::smc;

struct Rig {
	FakeEc ec; ctl::Control<FakeEc> c {ec}; Mailbox box; Broker<ctl::Control<FakeEc>> b {c, box};
	int rpm = 2590; bool sleeping = false, follow = true;
	double duty = 35;
	void sec(int n = 1) {                       // n seconds: EC ramps 1 % per second, then the driver's timer runs
		while (n--) {
			int goal = ec.target(ec.ram[2], ec.ram[5]);
			duty += std::max(-1.0, std::min(1.0, goal - duty));
			if (follow) { rpm = rpmFor(uint8_t(duty)); ec.setRpm(rpm); }
			b.tick(rpm, sleeping);
		}
	}
	bool auto_() { return ec.isBios() && !c.busy() && !box.manual(); }
	void bounds() { for (auto &w : ec.writes) { bool d = w.off == 0x74 || w.off == 0x7A; CHECK(d ? w.val >= 35 && w.val <= 75 : (w.off == 0x76 || w.off == 0x7C) && (w.val == 0 || w.val == 2)); } }
};

int main() {
	// conversion
	for (int i = 0; i < int(Points); i++) { CHECK(dutyFor(Curve[i].rpm) == Curve[i].duty); CHECK(rpmFor(Curve[i].duty) == Curve[i].rpm); }
	for (uint32_t r = 0, last = 35; r < 70000; r++) { uint8_t d = dutyFor(r); CHECK(d >= 35 && d <= 75 && d >= last); last = d; if (r >= 2570 && r <= 4500) CHECK(std::abs(int(rpmFor(d)) - int(r)) <= 33); }
	for (int r = 0; r < 16384; r++) { uint8_t x[2]; toFpe2(uint16_t(r), x); CHECK(fromFpe2(x) == r); }
	{ uint8_t x[2] = {0x35, 0x48}; CHECK(fromFpe2(x) == 3410); }

	// every duty through the keys, in the order Stats uses: mode, then target; and with the target first
	for (int d = 35; d <= 75; d += 5) for (bool targetFirst : {false, true}) {
		Rig r; r.sec(3); CHECK(r.auto_()); CHECK(r.box.target() == 2590 || r.box.target() == 2570);
		if (targetFirst) { r.box.setTarget(rpmFor(d)); r.sec(2); CHECK(r.auto_()); r.box.setManual(true); }
		else { r.box.setManual(true); r.box.setTarget(rpmFor(d)); }
		r.sec(); CHECK(r.ec.holds(d)); CHECK(r.b.bySmc()); CHECK(r.box.target() == rpmFor(d));
		size_t n = r.ec.writes.size(); r.sec(600); CHECK(r.ec.holds(d)); CHECK(r.ec.writes.size() == n);      // written once, held without renewal
		r.box.setManual(false); r.sec(); CHECK(r.auto_()); CHECK(r.c.restored); CHECK(!r.b.bySmc()); r.bounds();
	}
	{ // manual without a target keeps the present speed; a target then replaces it
		Rig r; r.ec.ram[2] = 75; r.sec(60); int was = r.rpm; CHECK(was > 3500); r.box.setManual(true); r.sec(); int held = r.c.target(); CHECK(std::abs(int(rpmFor(held)) - was) < 40);
		r.ec.ram[2] = 60; r.sec(60); CHECK(r.c.target() == held); CHECK(r.box.target() == rpmFor(held));
		r.box.setTarget(3410); r.sec(); CHECK(r.ec.holds(50)); r.box.setManual(false); r.sec(); CHECK(r.auto_());
		r.sec(60); r.box.setManual(true); r.sec(); CHECK(r.c.target() == 35);                             // the old target is gone
	}
	// out-of-range targets give the nearest end, 0 means "no target"
	for (auto p : {std::pair<int, int>{1, 35}, {1500, 35}, {2000, 35}, {5000, 75}, {16383, 75}, {0, 35}}) {   // 0: see below
		Rig r; r.sec(); r.box.setManual(true); r.box.setTarget(p.first); r.sec(); CHECK(r.ec.holds(p.second)); CHECK(r.box.target() >= MinRpm && r.box.target() <= MaxRpm); r.bounds();
	}
	{ // overheating: the EC takes over by itself while the keys still hold 35 %, and the guard stays quiet
		Rig r; r.box.setManual(true); r.box.setTarget(2570); r.sec(5); r.ec.ram[2] = 95; r.duty = 75; r.sec(120); CHECK(r.rpm == 4500); CHECK(r.ec.holds(35)); CHECK(!r.c.tripped);
		r.ec.ram[2] = 60; r.sec(60); CHECK(r.rpm == 2570);
	}
	{ // overheating and the EC does not react: back to the BIOS curve, keys automatic, latched until fanctl auto
		Rig r; r.follow = false; r.box.setManual(true); r.box.setTarget(2570); r.sec(3); r.ec.ram[2] = 95; r.sec(25);
		CHECK(r.auto_()); CHECK(r.c.tripped); CHECK(r.b.refused && std::strstr(r.b.refused, "full speed"));
		r.box.setManual(true); r.box.setTarget(3000); r.sec(3); CHECK(r.auto_()); CHECK(r.b.lease(50)); CHECK(r.auto_());
		r.ec.ram[2] = 60; r.follow = true; r.b.reset(); r.box.setManual(true); r.box.setTarget(3410); r.sec(); CHECK(r.ec.holds(50));
	}
	{ // sleep: restored before it returns, automatic after wake; a request that arrives early waits for the wake-up
		Rig r; r.box.setManual(true); r.box.setTarget(4080); r.sec(5); r.b.down("sleep"); r.sleeping = true; CHECK(r.auto_()); CHECK(r.c.restored);
		r.sec(5); CHECK(r.auto_()); r.box.setManual(true); r.box.setTarget(3410); size_t n = r.ec.writes.size(); r.sec(5); CHECK(r.ec.writes.size() == n && r.ec.isBios());
		r.sleeping = false; r.sec(); CHECK(r.ec.holds(50));
	}
	{ // right after wake the BIOS table is not there yet: keep trying, then take over
		Rig r; r.ec.ram[0x74] = 40; r.box.setManual(true); r.box.setTarget(3410); r.sec(10); CHECK(!r.c.busy() && r.box.manual()); CHECK(r.b.refused);
		r.ec.ram[0x74] = 35; r.sec(); CHECK(r.ec.holds(50)); CHECK(!r.b.refused);
	}
	{ // it never comes: give up and say automatic, so that the app shows the truth
		Rig r; r.ec.ram[1] = 0x1A; r.box.setManual(true); r.box.setTarget(3410); r.sec(19); CHECK(r.box.manual()); r.sec(); CHECK(!r.box.manual()); CHECK(r.ec.writes.empty()); CHECK(r.b.refused);
		r.sec(5); CHECK(r.box.target() == 2570);
	}
	{ // the BIOS rewrites its table once: taken up again by itself
		Rig r; r.box.setManual(true); r.box.setTarget(3410); r.sec(5); std::memcpy(r.ec.ram + 0x70, ctl::Balanced, 15); r.sec(4); CHECK(r.ec.holds(50)); CHECK(r.box.manual());
	}
	{ // something keeps rewriting it: do not fight for ever
		Rig r; r.box.setManual(true); r.box.setTarget(3410); int n = 0;
		while (r.box.manual() && ++n < 400) { if (n % 8 == 0) std::memcpy(r.ec.ram + 0x70, ctl::Balanced, 15); r.sec(); } CHECK(n < 200); r.sec(3); CHECK(r.auto_());
	}
	{ // once an hour is not a fight
		Rig r; r.box.setManual(true); r.box.setTarget(3410); for (int h = 0; h < 50; h++) { r.sec(3600); CHECK(r.ec.holds(50)); std::memcpy(r.ec.ram + 0x70, ctl::Balanced, 15); r.sec(4); } CHECK(r.box.manual());
	}
	{ // fanctl and the keys
		Rig r; CHECK(!r.b.lease(60)); r.sec(3); CHECK(r.ec.holds(60)); CHECK(!r.b.bySmc());
		r.box.setTarget(2890); r.sec(); CHECK(r.ec.holds(60));                                        // target alone changes nothing
		r.box.setManual(true); r.sec(); CHECK(r.ec.holds(40)); CHECK(r.b.bySmc()); CHECK(r.b.lease(60)); CHECK(r.ec.holds(40));
		r.sec(30); CHECK(r.ec.holds(40)); r.b.reset(); CHECK(r.auto_()); r.sec(5); CHECK(r.auto_());
		CHECK(!r.b.lease(60)); r.sec(12); CHECK(r.auto_()); CHECK(!std::strcmp(r.c.outcome, "lease expired"));  // the lease still ends by itself
	}
	{ // fanctl ends its own lease, and only that
		Rig r; CHECK(!r.b.lease(60)); r.sec(3); r.b.endLease(); CHECK(r.auto_() && r.c.restored); CHECK(r.b.resets == 0); r.b.endLease(); CHECK(r.auto_());
		CHECK(!r.b.lease(60)); r.box.setManual(true); r.box.setTarget(4080); r.b.endLease(); r.sec(); CHECK(r.ec.holds(65) && r.b.bySmc());       // the app was faster than the timer
		r.b.endLease(); CHECK(r.ec.holds(65)); r.sec(30); CHECK(r.ec.holds(65) && r.box.manual() && r.box.target() == 4080);
		r.b.reset(); CHECK(r.auto_()); CHECK(r.b.resets == 1); r.sec(5); CHECK(r.auto_());
	}
	for (int wait : {0, 1, 5}) { // the protection has tripped: ending the lease does not unlock it, nor hide the reason
		Rig r; CHECK(!r.b.lease(50)); r.follow = false; r.ec.setRpm(0); r.rpm = 0; int n = 0; while (!r.c.tripped && ++n < 100) { r.b.lease(50); r.sec(); } r.sec(wait);
		r.b.endLease(); CHECK(r.c.tripped); r.sec(5); CHECK(r.auto_() && r.c.restored); CHECK(!std::strcmp(r.c.outcome, "fan speed reading is implausible"));
		r.ec.setRpm(2590); CHECK(r.b.lease(50)); CHECK(r.auto_()); r.b.reset(); CHECK(!r.c.tripped); CHECK(!r.b.lease(50)); r.b.reset(); CHECK(r.auto_());
	}
	{ // a restore that failed at sleep is made up for after wake, and then the app's request goes through
		Rig r; r.box.setManual(true); r.box.setTarget(3410); r.sec(5); r.ec.dead = true; r.b.down("sleep"); r.sleeping = true; r.sec(3); CHECK(!r.c.restored); r.ec.dead = false; r.sec(3); CHECK(r.ec.holds(50));
		r.box.setManual(true); r.box.setTarget(4080); r.sleeping = false; r.sec(2); CHECK(r.ec.holds(65) && r.b.bySmc()); r.box.setManual(false); r.sec(); CHECK(r.auto_() && r.c.restored); r.bounds();
	}
	{ // target 0 while manual is FanBar's "idle": slow down to 35 %, do not keep the present speed
		Rig r; r.box.setManual(true); r.box.setTarget(3410); r.sec(30); r.box.setManual(true); r.box.setTarget(0); r.sec(30);
		CHECK(r.ec.holds(35)); CHECK(r.rpm == 2570); CHECK(r.box.target() == 2570); CHECK(r.b.bySmc());
		r.box.setManual(true); r.box.setTarget(4080); r.sec(); CHECK(r.ec.holds(65));
	}
	{ // FanBar gives the fan back with mode 0, then target 0: stays automatic, and a later manual mode has no stale target
		Rig r; r.ec.ram[2] = 75; r.sec(60); int was = r.rpm; r.box.setManual(true); r.box.setTarget(2570); r.sec(3); r.box.setManual(false); r.box.setTarget(0); r.sec(); CHECK(r.auto_()); CHECK(!r.box.load().written);
		r.sec(60); CHECK(r.rpm == was); r.box.setManual(true); r.sec(); CHECK(r.c.target() == dutyFor(was));
	}
	{ // manual without a target: the held speed does not follow the EC's own overheat burst
		Rig r; r.ec.ram[2] = 70; r.sec(60); r.box.setManual(true); r.sec(); int held = r.c.target(); CHECK(held < 50); r.ec.ram[2] = 95; r.duty = 75; r.sec(30); CHECK(r.rpm == 4500);
		CHECK(r.c.target() == held); r.ec.ram[2] = 60; r.sec(60); CHECK(r.rpm == rpmFor(uint8_t(held)));
	}
	{ // manual without a target that is never accepted: F0Tg shows the real speed again afterwards
		Rig r; r.ec.ram[1] = 0x1A; r.ec.ram[2] = 80; r.sec(60); CHECK(r.rpm > 3800); r.box.setManual(true); r.sec(20); CHECK(!r.box.manual()); r.ec.ram[2] = 60; r.sec(60); CHECK(r.box.target() == 2570);
	}
	{ // when the protection trips, the keys say so in the same second
		Rig r; r.follow = false; r.box.setManual(true); r.box.setTarget(2570); r.ec.ram[2] = 95; int n = 0; while (!r.c.tripped && ++n < 100) r.sec(); CHECK(r.c.tripped && !r.box.manual() && !r.b.bySmc());
	}
	{ // a request that arrives while an old one is being dropped is not lost
		Mailbox m; m.setManual(true); Request old = m.load(); m.setTarget(3000); CHECK(!m.drop(old)); CHECK(m.manual() && m.target() == 3000); CHECK(m.drop(m.load())); CHECK(!m.manual());
	}
	{ // ... even when it asks for exactly the same as before
		Mailbox m; m.setManual(true); m.setTarget(3000); Request old = m.load(); m.setTarget(3000); CHECK(!m.drop(old)); CHECK(m.manual());
	}
	{ // concurrent writers and the timer: never a torn or out-of-range state
		Mailbox m; std::atomic<bool> stop {false}; std::atomic<long> bad {0};
		std::thread a([&] { for (int i = 0; i < 300000; i++) m.setManual(i & 1); }), b([&] { for (int i = 0; i < 300000; i++) m.setTarget(i % 9000); }),
			t([&] { while (!stop) { Request r = m.load(); if (r.written && (r.rpm < MinRpm || r.rpm > MaxRpm)) bad++; if (!r.written && r.rpm) bad++; if (m.target() < MinRpm) bad++; m.drop(r); m.show(r.rpm); } });
		a.join(); b.join(); stop = true; t.join(); CHECK(bad == 0); m.setManual(true); m.setTarget(3410); CHECK(m.manual() && m.target() == 3410);
	}
	std::printf("%ld checks, %ld failures\n", checks, failures);
	return failures != 0;
}
