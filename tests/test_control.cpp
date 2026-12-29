// Runs the control logic (nfb_control.hpp) against a simulated EC, including failures. Build and run: tests/run.sh
#include "fake_ec.hpp"
using namespace nfb::ctl;

struct Rig {
	FakeEc ec; Control<FakeEc> c {ec}; uint8_t before[256];
	Rig() { std::memcpy(before, ec.ram, 256); }
	bool untouched() { return !std::memcmp(before + 0x70, ec.ram + 0x70, 15); }
	bool holds(int d) { return ec.ram[0x74] == d && ec.ram[0x7A] == d && ec.ram[0x76] == 0 && ec.ram[0x7C] == 0; }
	int drain(std::function<void(int)> hook = {}) {      // tick without renewing until idle
		int n = 0;
		while (c.busy()) { if (++n > 200) { CHECK(!"never ends"); break; } if (hook) hook(n); c.tick(); }
		return n;
	}
	void invariants() {                         // hold in every scenario
		CHECK(!ec.open); CHECK(!c.busy()); CHECK(c.target() == 0); CHECK(c.lease == 0);
		for (auto &w : ec.writes) {
			bool d = w.off == 0x74 || w.off == 0x7A, s = w.off == 0x76 || w.off == 0x7C;
			CHECK(d || s); CHECK(d ? w.val >= 35 && w.val <= 75 : w.val == 0 || w.val == 2);
		}
		for (int i = 0; i < 256; i++) if (i != 0x74 && i != 0x7A && i != 0x76 && i != 0x7C && i > 9) CHECK(ec.ram[i] == before[i]);
	}
	bool is(const char *o) { return !std::strcmp(c.outcome, o); }
};

int main() {
	for (int d = 35; d <= 75; d++) { // every duty: takes effect, stays as long as it is renewed, ends when it is not
		Rig r; CHECK(!r.c.set(d)); CHECK(r.holds(d)); CHECK(r.c.target() == d);
		for (int i = 0; i < 60; i++) { r.c.tick(); if (i % 3 == 0) CHECK(!r.c.set(d)); CHECK(r.holds(d)); }
		CHECK(r.ec.writes.size() == 4);         // renewing does not write again
		CHECK(!r.c.set(d)); int n = r.drain(); CHECK(n == 11); CHECK(r.is("lease expired")); CHECK(!r.c.tripped); CHECK(r.c.restored && r.untouched()); r.invariants();
		CHECK(!r.c.set(d)); r.c.stop("released by user"); CHECK(r.c.restored && r.untouched()); CHECK(r.c.sessions == 2); r.invariants();
	}
	for (uint32_t d : {0u, 1u, 34u, 76u, 100u, 255u, 256u + 50u, 0xFFFFFFFFu}) { // out of range: nothing happens, also while active
		Rig r; CHECK(r.c.set(d)); CHECK(r.ec.writes.empty() && r.ec.opens == 0 && !r.c.busy());
		CHECK(!r.c.set(50)); size_t n = r.ec.writes.size(); CHECK(r.c.set(d)); CHECK(r.holds(50) && r.ec.writes.size() == n); r.c.stop("x"); r.invariants();
	}
	{ // an out-of-range request must not renew the lease either
		Rig r; CHECK(!r.c.set(50)); int n = r.drain([&](int) { r.c.set(99); }); CHECK(n == 11); CHECK(r.untouched()); r.invariants();
	}
	for (int from : {0, 35, 50, 75}) for (int to : {35, 42, 50, 75}) { // changing: only the two duties are written
		Rig r; if (from) CHECK(!r.c.set(from)); size_t n = r.ec.writes.size(); CHECK(!r.c.set(to)); CHECK(r.holds(to));
		CHECK(r.ec.writes.size() - n == (from == 0 ? 4u : from == to ? 0u : 2u)); r.c.stop("x"); CHECK(r.untouched()); r.invariants();
	}
	// after every single store, at every temperature: never slower than both the state before and the state after,
	// and the EC's overheat rule always applies
	for (int from : {0, 35, 50, 75}) for (int to : {0, 35, 50, 75}) for (int cpu = 30; cpu <= 100; cpu += 1) for (int dimm : {30, 55, 57, 59, 60, 70}) {
		Rig r; if (from) r.c.set(from);
		int a = r.ec.target(cpu, dimm), low = 999; r.ec.onWrite = [&] { low = std::min(low, r.ec.target(cpu, dimm)); };
		if (to) r.c.set(to); else r.c.stop("x");
		int b = r.ec.target(cpu, dimm); if (low != 999) CHECK(low >= std::min(a, b));
		if (cpu >= 85 || dimm >= 60) CHECK(a == 75 && b == 75 && (low == 999 || low == 75)); else if (to) CHECK(b == to);
	}
	// every single changed parameter, and the version, refuses without a write or a writable mapping
	for (int off : {0x00, 0x01, 0x70, 0x71, 0x72, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7A, 0x7B, 0x7C, 0x7D, 0x7E})
		for (int v : {0x00, 0xFF, 1 + int(FakeEc().ram[off])}) {
			if (v == FakeEc().ram[off]) continue;
			Rig r; r.ec.ram[off] = uint8_t(v); CHECK(r.c.set(50)); CHECK(r.ec.writes.empty() && r.ec.opens == 0 && !r.c.busy());
		}
	{ Rig r; r.ec.dead = true; CHECK(r.c.set(50)); CHECK(r.ec.writes.empty()); }
	{ Rig r; r.ec.setRpm(0); CHECK(r.c.set(50)); CHECK(r.ec.writes.empty()); }
	{ Rig r; r.ec.mapFails = true; CHECK(r.c.set(50)); CHECK(r.ec.writes.empty() && !r.c.busy() && r.untouched()); }

	for (int off : {0x74, 0x7A, 0x76, 0x7C}) { // one byte cannot be written: the others are taken back at once
		Rig r; r.ec.protect = off; CHECK(r.c.set(50)); CHECK(r.is("write did not take")); CHECK(r.untouched());
		CHECK(r.c.busy()); CHECK(r.c.set(50)); CHECK(r.untouched()); r.drain(); CHECK(r.c.restored); r.invariants();
	}
	for (int off : {0x74, 0x7A}) { // ... or stops being writable later, when the duty changes: the old value is ours too
		Rig r; CHECK(!r.c.set(50)); r.ec.protect = off; CHECK(r.c.set(60)); r.ec.protect = -1; r.drain();
		CHECK(r.is("write did not take")); CHECK(r.c.restored && r.untouched()); r.invariants();
	}
	for (bool renew : {false, true}) { // BIOS writes its table again (as it does after wake)
		Rig r; CHECK(!r.c.set(50)); std::memcpy(r.ec.ram + 0x70, Balanced, 15);
		if (renew) CHECK(r.c.set(50)); else r.c.tick();
		CHECK(r.is("parameters changed by something else")); r.drain(); CHECK(r.c.restored && r.untouched()); r.invariants();
		CHECK(!r.c.set(50)); r.c.stop("x"); CHECK(r.untouched());                      // and can be used again
	}
	{ // someone else sets 574 to 80: not ours, must not be overwritten, and must be reported
		Rig r; CHECK(!r.c.set(50)); r.ec.ram[0x74] = 80; r.drain();
		CHECK(r.ec.ram[0x74] == 80 && r.ec.ram[0x7A] == 35 && r.ec.ram[0x76] == 2 && r.ec.ram[0x7C] == 2);
		CHECK(!r.c.restored); r.invariants(); CHECK(r.c.set(50));
	}
	{ // someone else changes an overheat limit: give the fan back
		Rig r; CHECK(!r.c.set(35)); r.ec.ram[0x73] = 98; r.c.tick(); CHECK(r.ec.ram[0x76] == 2); r.drain(); CHECK(!r.c.restored);
	}
	{ Rig r; r.ec.ignoreRestores = 7; CHECK(!r.c.set(50)); r.drain(); CHECK(r.c.restored && r.untouched()); r.invariants(); }
	{ // restoring never works: give up after 10 attempts, say so, refuse further use
		Rig r; r.ec.ignoreRestores = 100000; CHECK(!r.c.set(50)); CHECK(r.drain() == 19); CHECK(!r.c.restored); r.invariants(); CHECK(r.c.set(50));
	}
	// a slope that does not come back: its duty must stay, so that the fan is never slower than the BIOS curve or our own value
	for (int off : {0x76, 0x7C}) for (int duty : {35, 50, 75}) for (int cpu = 30; cpu <= 100; cpu++) for (int dimm : {30, 55, 57, 59, 60}) for (bool byStop : {true, false}) {
		Rig r; r.ec.ram[2] = uint8_t(cpu); r.ec.ram[5] = uint8_t(dimm); int bios = r.ec.target(cpu, dimm);
		CHECK(!r.c.set(duty)); int ours = r.ec.target(cpu, dimm), low = 999; r.ec.onWrite = [&] { low = std::min(low, r.ec.target(cpu, dimm)); };
		r.ec.protect = off; if (byStop) r.c.stop("x"); else for (int i = 0; i < 30; i++) r.c.tick();
		int now = r.ec.target(cpu, dimm); CHECK(now >= std::min(bios, ours)); CHECK(low >= std::min(bios, ours)); CHECK(!r.c.restored && !r.c.busy());
		CHECK(r.c.set(50)); r.ec.protect = -1; r.c.tick(); CHECK(r.c.restored && r.untouched()); r.invariants();                    // writable again: done one tick later
		CHECK(!r.c.set(50)); r.c.stop("x"); CHECK(r.untouched());
	}
	for (int off : {0x74, 0x7A}) { // the same for a duty
		Rig r; CHECK(!r.c.set(60)); r.ec.protect = off; r.c.stop("x"); CHECK(!r.c.restored); r.c.tick(); CHECK(r.ec.ram[off] == 60); r.ec.protect = -1; r.c.tick(); CHECK(r.c.restored && r.untouched()); r.invariants();
	}
	{ // the EC does not answer while the Mac goes to sleep: restored as soon as it does
		Rig r; CHECK(!r.c.set(50)); r.ec.dead = true; r.c.stop("sleep"); CHECK(!r.c.restored); size_t n = r.ec.writes.size(); for (int i = 0; i < 30; i++) r.c.tick(); CHECK(r.ec.writes.size() == n);
		r.ec.dead = false; CHECK(r.holds(50)); r.c.tick(); CHECK(r.c.restored && r.untouched()); r.invariants(); n = r.ec.writes.size(); int o = r.ec.opens; for (int i = 0; i < 30; i++) r.c.tick(); CHECK(r.ec.writes.size() == n && r.ec.opens == o);
	}
	{ // ... or the BIOS has written its table meanwhile: nothing left to write
		Rig r; CHECK(!r.c.set(50)); r.ec.dead = true; r.c.stop("sleep"); r.ec.dead = false; std::memcpy(r.ec.ram + 0x70, Balanced, 15); size_t n = r.ec.writes.size(); int o = r.ec.opens; r.c.tick(); CHECK(r.c.restored && r.ec.writes.size() == n && r.ec.opens == o); r.invariants();
	}
	for (int off : {0x70, 0x72, 0x73, 0x74, 0x75, 0x76, 0x79, 0x7C, 0x7E, 0x01}) { // ... or something else has: a table that is not ours is left alone
		Rig r; CHECK(!r.c.set(50)); r.ec.dead = true; r.c.stop("sleep"); r.ec.dead = false; r.ec.ram[off] = 90; uint8_t was[256]; std::memcpy(was, r.ec.ram, 256); size_t n = r.ec.writes.size();
		for (int i = 0; i < 30; i++) r.c.tick(); CHECK(!r.c.restored && r.ec.writes.size() == n && !std::memcmp(was, r.ec.ram, 256));
	}
	{ // no writable mapping for the second attempt: keeps trying
		Rig r; CHECK(!r.c.set(50)); r.ec.protect = 0x76; r.c.stop("x"); r.ec.protect = -1; r.ec.mapFails = true; r.c.tick(); CHECK(!r.c.restored && !r.c.busy()); r.ec.mapFails = false; r.c.tick(); CHECK(r.c.restored && r.untouched()); r.invariants();
	}
	{ // EC stops answering for 4 s, then returns with our values still set
		Rig r; CHECK(!r.c.set(50)); r.drain([&](int k) { r.ec.dead = k >= 3 && k < 7; }); CHECK(r.c.restored && r.untouched()); r.invariants();
	}
	for (int at = 0; at <= 11; at++) { // sleep, shutdown, unload at any moment
		Rig r; CHECK(!r.c.set(60)); for (int i = 0; i < at; i++) r.c.tick();
		bool was = r.c.busy(); r.c.stop("x"); CHECK(r.c.restored && r.untouched()); CHECK(r.is(was ? "x" : "lease expired"));
		size_t n = r.ec.writes.size(); r.c.tick(); r.c.stop("y"); CHECK(r.ec.writes.size() == n); r.invariants();     // a late timer does nothing
	}
	{ // the first restores are lost right when the Mac goes to sleep: there is no later tick, so stop() must keep trying
		Rig r; CHECK(!r.c.set(60)); r.ec.ignoreRestores = 6; r.c.stop("x"); CHECK(r.c.restored && r.untouched()); r.invariants();
	}
	{ // fan stands still or the reading is broken
		Rig r; CHECK(!r.c.set(50)); int n = 0; while (r.c.busy() && ++n < 100) { if (n > 5) r.ec.setRpm(300); r.c.set(50); r.c.tick(); }
		CHECK(r.is("fan speed reading is implausible")); CHECK(n == 11); CHECK(r.untouched()); r.invariants();
		r.ec.setRpm(2590); CHECK(r.c.tripped); CHECK(r.c.set(50)); CHECK(!r.c.busy() && r.untouched());        // stays off ...
		r.c.clearTrip(); CHECK(!r.c.set(50)); CHECK(r.holds(50)); r.c.stop("x"); CHECK(r.untouched());        // ... until acknowledged
	}
	for (int bad : {6001, 0xFFFF}) for (int cpu : {60, 95}) { // implausibly high: not a proof that the fan is fast, also while overheated
		Rig r; CHECK(!r.c.set(35)); r.ec.ram[2] = uint8_t(cpu); r.ec.setRpm(bad); int n = 0; while (r.c.busy() && ++n < 100) { r.c.set(35); r.c.tick(); }
		CHECK(r.is("fan speed reading is implausible")); CHECK(n == 6); CHECK(r.c.tripped && r.untouched()); r.invariants();
	}
	{ // overheated, the EC does nothing, and the reading flickers: the bad readings do not reset the 20 s
		Rig r; CHECK(!r.c.set(35)); r.ec.ram[2] = 95; int n = 0; while (r.c.busy() && ++n < 100) { r.ec.setRpm(n % 3 ? 2590 : 0xFFFF); r.c.set(35); r.c.tick(); } CHECK(r.is("EC did not go to full speed at its overheat limit")); CHECK(n == 21);
	}
	{ // short bad readings and the highest real speed are fine
		Rig r; CHECK(!r.c.set(75)); for (int i = 0; i < 60; i++) { r.ec.setRpm(i % 5 ? 0xFFFF : 4525); r.c.set(75); r.c.tick(); } CHECK(r.holds(75));
	}
	{ // a short glitch is not a reason
		Rig r; CHECK(!r.c.set(50)); for (int i = 0; i < 60; i++) { r.ec.setRpm(i % 5 ? 0 : 3400); r.c.set(50); r.c.tick(); } CHECK(r.holds(50));
	}
	for (int off : {2, 5}) { // overheated but the EC does not speed up: give the fan back
		Rig r; CHECK(!r.c.set(35)); r.ec.ram[off] = off == 2 ? 85 : 60; int n = 0; while (r.c.busy() && ++n < 100) { r.c.set(35); r.c.tick(); }
		CHECK(r.is("EC did not go to full speed at its overheat limit")); CHECK(n == 21); CHECK(r.untouched()); r.invariants(); CHECK(r.c.tripped);
	}
	{ // overheated and the EC does its job: keep going
		Rig r; CHECK(!r.c.set(35)); r.ec.ram[2] = 95;
		for (int i = 0; i < 100; i++) { r.ec.setRpm(std::min(4500, 2590 + 200 * i)); r.c.set(35); r.c.tick(); } CHECK(r.holds(35));
	}
	std::printf("%ld checks, %ld failures\n", checks, failures);
	return failures != 0;
}
