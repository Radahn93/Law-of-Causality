// The driver's real control code with a simulated EC behind a C interface, for test_together.py.
// setDuty() and reset() do what NUCFanBridge::setProperties() does; second() is one tick of the timer.
#include "fake_ec.hpp"
#include "nfb_smc.hpp"

struct Model {
	FakeEc ec; nfb::ctl::Control<FakeEc> c {ec}; nfb::smc::Mailbox box; nfb::smc::Broker<decltype(c)> b {c, box};
	double duty = 35; int stuckRpm = -1;
};
static Model *m;
static int rpm() { return m->ec.read(8) << 8 | m->ec.read(9); }

extern "C" {
void create() { delete m; m = new Model; }
const char *setDuty(int d) { if (d) return m->b.lease(uint32_t(d)); m->b.endLease(); return nullptr; }
const char *setDuty041(int d) { if (d) return m->b.lease(uint32_t(d)); m->b.reset(); m->b.resets = 0; return nullptr; }     // up to 0.4.1
void reset() { m->b.reset(); }
void second() {
	int goal = m->ec.target(m->ec.ram[2], m->ec.ram[5]);
	m->duty += std::max(-1.0, std::min(1.0, goal - m->duty));
	m->ec.setRpm(m->stuckRpm >= 0 ? m->stuckRpm : nfb::smc::rpmFor(uint8_t(m->duty)));
	m->b.tick(uint32_t(rpm()), false);
}
void stickRpm(int r) { m->stuckRpm = r; }
void sleepNow() { m->b.down("system went to sleep or shut down"); }
void poke(int off, int v) { m->ec.ram[off] = uint8_t(v); }
void setManual(int on) { m->box.setManual(on); }
void setTarget(int r) { m->box.setTarget(uint32_t(r)); }
int manual() { return m->box.manual(); }
int keyTarget() { return m->box.target(); }
int written() { nfb::smc::Request r = m->box.load(); return r.written ? r.rpm : 0; }
int duty() { return m->c.target(); }
int bySmc() { return m->b.bySmc(); }
int restored() { return m->c.restored; }
int tripped() { return m->c.tripped; }
int resets() { return int(m->b.resets); }
int sessions() { return int(m->c.sessions); }
int lease() { return int(m->c.lease); }
int isBios() { return m->ec.isBios(); }
const char *state() { return m->c.stateName(); }
const char *outcome() { return m->c.outcome; }
const uint8_t *window() { return m->ec.ram; }
}
