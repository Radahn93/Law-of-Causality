//
// NUCFanBridge 0.4.2 - NUC8 (Bean Canyon) EC parameter window.
//
// Always      Maps 256 bytes at 0xFE410500 READ-ONLY and publishes them in the IORegistry.
// -nfbctl     Lets the fan be held at 35-75 %, in two ways:
//               fan apps   write Apple's SMC keys F0Md, F0Tg and "FS! " (nfb_keys.cpp, nfb_smc.hpp)
//               fanctl.py  sets property "Duty" as root and must renew it within 10 s; 0 ends its own lease;
//                          property "Reset" gives the fan back whoever controls it, and unlocks the protection
//             The BIOS values go back at once on sleep, shutdown and unload. A writable mapping exists only
//             while a duty is held. See nfb_control.hpp for the limits.
//
//   ioreg -lw0 -r -c NUCFanBridge        each query takes a fresh snapshot
//   boot-arg -nfboff                     do not attach at all
//   boot-arg -nfbctl                     allow control
//
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOMessage.h>
#include <IOKit/IOService.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/pci/IOPCIDevice.h>
#include <IOKit/pwr_mgt/RootDomain.h>
#include <pexpert/pexpert.h>

#include "nfb_keys.hpp"
#include "nfb_smc.hpp"
#include "nfb_window.hpp"

#define NFB_STR_(x) #x
#define NFB_STR(x) NFB_STR_(x)

// The window as the control logic sees it. All members are guarded by NUCFanBridge::lock.
struct Window {
	const volatile uint8_t *ro {nullptr};       // valid while NUCFanBridge::map is held
	IOMemoryDescriptor *wdesc {nullptr};
	IOMemoryMap *wmap {nullptr};
	volatile uint8_t *rw {nullptr};             // valid only between openWrite() and closeWrite()

	uint8_t read(uint8_t off) { return ro ? ro[off] : 0xFF; }

	bool openWrite() {
		wdesc = IOMemoryDescriptor::withPhysicalAddress(nfb::WindowPhys, nfb::WindowSize, kIODirectionOutIn);
		if (wdesc)
			wmap = wdesc->map(kIOMapInhibitCache);
		if (!ro || !wmap || wmap->getLength() < nfb::WindowSize) {
			closeWrite();
			return false;
		}
		rw = reinterpret_cast<volatile uint8_t *>(wmap->getVirtualAddress());
		return true;
	}

	void closeWrite() {
		rw = nullptr;
		OSSafeReleaseNULL(wmap);
		OSSafeReleaseNULL(wdesc);
	}

	// The only stores to the EC in this driver. The range is checked again here, right before the store.
	void putDuty(nfb::ctl::DutySlot slot, uint8_t duty) {
		if (!rw || duty < nfb::ctl::MinDuty || duty > nfb::ctl::MaxDuty)
			return;
		switch (slot) {
			case nfb::ctl::DutySlot::Primary:   rw[0x74] = duty; break;
			case nfb::ctl::DutySlot::Secondary: rw[0x7A] = duty; break;
		}
	}
	void putSlope(nfb::ctl::SlopeSlot slot, nfb::ctl::Slope slope) {
		if (!rw)
			return;
		switch (slot) {
			case nfb::ctl::SlopeSlot::Primary:   rw[0x76] = slope == nfb::ctl::Slope::Flat ? 0 : 2; break;
			case nfb::ctl::SlopeSlot::Secondary: rw[0x7C] = slope == nfb::ctl::Slope::Flat ? 0 : 2; break;
		}
	}
};

class NUCFanBridge : public IOService {
	OSDeclareDefaultStructors(NUCFanBridge)

	IOLock *lock {nullptr};
	IOMemoryDescriptor *desc {nullptr};
	IOMemoryMap *map {nullptr};
	uint32_t snapshots {0};
	Window window;                              // guarded by lock

	using Control = nfb::ctl::Control<Window>;
	Control control {window};                   // guarded by lock
	nfb::smc::Mailbox mailbox;                  // lock-free, written by the SMC key handlers
	nfb::smc::Broker<Control> broker {control, mailbox};   // guarded by lock
	const void *published[5] {};                // guarded by lock
	bool armed {false}, sleeping {false};       // guarded by lock
	IOWorkLoop *workLoop {nullptr};
	IOTimerEventSource *timer {nullptr};
	IONotifier *powerNotifier {nullptr};
	IONotifier *smcNotifier {nullptr};

	const char *mapWindow(IOPCIDevice *lpc);
	void unmapWindow();
	void snapshot();

	bool arm();
	void disarm();
	void publishControl(bool force);
	void onTimer(IOTimerEventSource *sender);
	static IOReturn onPower(void *target, void *ref, UInt32 type, IOService *provider, void *arg, vm_size_t size);

public:
	IOService *probe(IOService *provider, SInt32 *score) override;
	bool start(IOService *provider) override;
	void stop(IOService *provider) override;
	void free() override;
	bool serializeProperties(OSSerialize *s) const override;
	IOReturn setProperties(OSObject *properties) override;
};

OSDefineMetaClassAndStructors(NUCFanBridge, IOService)

static bool bootFlag(const char *name) {
	int value = 0;
	return PE_parse_boot_argn(name, &value, sizeof(value));
}

IOService *NUCFanBridge::probe(IOService *provider, SInt32 *score) {
	return bootFlag("-nfboff") ? nullptr : IOService::probe(provider, score);
}

bool NUCFanBridge::start(IOService *provider) {
	if (!IOService::start(provider))
		return false;

	auto lpc = OSDynamicCast(IOPCIDevice, provider);
	lock = IOLockAlloc();
	if (!lpc || !lock) {
		IOService::stop(provider);
		return false;
	}

	// Stay attached when the window is unusable, so that ioreg can say why.
	const char *status = mapWindow(lpc);
	bool writable = window.ro && bootFlag("-nfbctl") && arm();
	setProperty("Version", NFB_STR(MODULE_VERSION));
	setProperty("Access", writable ? "control" : "read-only");
	setProperty("Status", status);
	IOLog("NUCFanBridge: " NFB_STR(MODULE_VERSION) " %s: %s\n", writable ? "control" : "read-only", status);
	snapshot();
	registerService();                          // lets user space find us by class name
	return true;
}

const char *NUCFanBridge::mapWindow(IOPCIDevice *lpc) {
	uint32_t lgmr = lpc->configRead32(nfb::LgmrReg);
	setProperty("LGMR", lgmr, 32);

	switch (nfb::checkLgmr(lgmr)) {
		case nfb::Decode::Disabled:  return "LGMR range is off, nothing mapped";
		case nfb::Decode::OtherBase: return "LGMR base is not 0xFE410000, nothing mapped";
		case nfb::Decode::Ok:        break;
	}

	desc = IOMemoryDescriptor::withPhysicalAddress(nfb::WindowPhys, nfb::WindowSize, kIODirectionIn);
	if (desc)
		map = desc->map(kIOMapReadOnly | kIOMapInhibitCache);
	if (!map || map->getLength() < nfb::WindowSize) {
		unmapWindow();
		return "mapping failed";
	}
	window.ro = reinterpret_cast<const volatile uint8_t *>(map->getVirtualAddress());
	return "ok";
}

void NUCFanBridge::unmapWindow() {
	window.ro = nullptr;
	OSSafeReleaseNULL(map);
	OSSafeReleaseNULL(desc);
}

// Byte reads only, like the BIOS and the EC's own firmware do.
void NUCFanBridge::snapshot() {
	uint8_t copy[nfb::WindowSize];
	IOLockLock(lock);
	if (window.ro && !sleeping) {               // while going to sleep the last copy stays
		for (uint32_t i = 0; i < nfb::WindowSize; i++)
			copy[i] = window.ro[i];
		setProperty("Window", copy, sizeof(copy));
		setProperty("Snapshots", ++snapshots, 32);
	}
	IOLockUnlock(lock);
}

bool NUCFanBridge::serializeProperties(OSSerialize *s) const {
	if (lock)
		const_cast<NUCFanBridge *>(this)->snapshot();
	return IOService::serializeProperties(s);
}

// MARK: - control

bool NUCFanBridge::arm() {
	workLoop = IOWorkLoop::workLoop();
	timer = IOTimerEventSource::timerEventSource(this, OSMemberFunctionCast(IOTimerEventSource::Action, this, &NUCFanBridge::onTimer));
	if (workLoop && timer && workLoop->addEventSource(timer) == kIOReturnSuccess) {
		timer->enable();
		powerNotifier = registerPrioritySleepWakeInterest(&NUCFanBridge::onPower, this);
	}
	if (!powerNotifier) {                       // without it a sleep could interrupt the restore
		disarm();
		return false;
	}
	IOLockLock(lock);
	armed = true;
	publishControl(true);
	IOLockUnlock(lock);
	if (timer->setTimeoutMS(nfb::ctl::TickMs) != kIOReturnSuccess) {
		disarm();
		return false;
	}
	smcNotifier = nfb::keys::publish(this, mailbox);     // without it fanctl still works
	return true;
}

// Must not be called with the lock held: both callbacks take it, and removal waits for them.
void NUCFanBridge::disarm() {
	if (smcNotifier) {
		smcNotifier->remove();
		smcNotifier = nullptr;
	}
	if (powerNotifier) {
		powerNotifier->remove();
		powerNotifier = nullptr;
	}
	IOLockLock(lock);
	armed = false;
	broker.down("driver stopped");
	IOLockUnlock(lock);
	if (timer) {
		timer->cancelTimeout();
		timer->disable();
		if (timer->getWorkLoop())
			workLoop->removeEventSource(timer);
	}
	OSSafeReleaseNULL(timer);
	OSSafeReleaseNULL(workLoop);
}

// While nothing is going on this is called every second too, so it writes only when something has changed.
void NUCFanBridge::publishControl(bool force) {
	auto request = mailbox.load();
	const void *now[5] {control.outcome, broker.refused, reinterpret_cast<const void *>(uintptr_t(request.raw)), control.stateName(),
	                    reinterpret_cast<const void *>(uintptr_t(control.restored))};
	bool changed = force || control.busy();
	for (int i = 0; i < 5; i++) {
		changed |= now[i] != published[i];
		published[i] = now[i];
	}
	if (!changed)
		return;
	setProperty("CtlState", control.stateName());
	setProperty("CtlBy", !control.busy() ? "BIOS" : broker.bySmc() ? "SMC keys" : "fanctl");
	setProperty("CtlDuty", control.target(), 32);
	setProperty("CtlLease", control.lease, 32);
	setProperty("CtlOutcome", control.outcome);
	setProperty("CtlRestored", control.restored);
	setProperty("CtlTripped", control.tripped);
	setProperty("CtlSessions", control.sessions, 32);
	setProperty("CtlResets", broker.resets, 32);
	setProperty("SmcManual", request.manual);
	setProperty("SmcTarget", request.written ? request.rpm : 0, 32);
	if (broker.refused)
		setProperty("SmcRefused", broker.refused);
	else
		removeProperty("SmcRefused");
}

IOReturn NUCFanBridge::setProperties(OSObject *properties) {
	auto dict = OSDynamicCast(OSDictionary, properties);
	auto number = dict ? OSDynamicCast(OSNumber, dict->getObject("Duty")) : nullptr;
	bool reset = dict && dict->getObject("Reset");
	if (!number && !reset)
		return IOService::setProperties(properties);
	if (IOUserClient::clientHasPrivilege(current_task(), kIOClientPrivilegeAdministrator) != kIOReturnSuccess)
		return kIOReturnNotPrivileged;
	uint64_t duty = reset ? 0 : number->unsigned64BitValue();   // 64 bits, so that nothing is truncated into range
	if (duty != 0 && (duty < nfb::ctl::MinDuty || duty > nfb::ctl::MaxDuty))
		return kIOReturnBadArgument;

	IOReturn result = kIOReturnSuccess;
	IOLockLock(lock);
	if (!armed) {
		result = kIOReturnNotPermitted;
	} else {
		if (reset) {
			broker.reset();
		} else if (duty == 0) {
			broker.endLease();
		} else {
			const char *why = sleeping ? "system is going to sleep" : broker.lease(uint32_t(duty));
			if (why) {
				result = kIOReturnNotReady;
				setProperty("CtlRefused", why);
			} else {
				removeProperty("CtlRefused");
			}
		}
		publishControl(true);
	}
	IOLockUnlock(lock);
	return result;
}

// Every second for as long as control is allowed: serves the SMC keys, counts down leases, watches the fan.
void NUCFanBridge::onTimer(IOTimerEventSource *sender) {
	IOLockLock(lock);
	if (armed) {
		if (!sleeping)                              // leave the EC alone until the system is coming up again
			broker.tick(uint32_t(window.read(8)) << 8 | window.read(9), false);
		if (sender->setTimeoutMS(nfb::ctl::TickMs) != kIOReturnSuccess) {
			broker.down("timer failed");
			armed = false;
		}
		publishControl(false);
	}
	IOLockUnlock(lock);
}

IOReturn NUCFanBridge::onPower(void *target, void *ref, UInt32 type, IOService *provider, void *arg, vm_size_t size) {
	auto self = static_cast<NUCFanBridge *>(target);
	bool down = type == kIOMessageSystemWillSleep || type == kIOMessageSystemWillPowerOff || type == kIOMessageSystemWillRestart;
	bool up = type == kIOMessageSystemWillPowerOn || type == kIOMessageSystemHasPoweredOn;
	if (!down && !up)
		return kIOReturnUnsupported;
	IOLockLock(self->lock);
	self->sleeping = down;
	if (down) {
		self->broker.down("system went to sleep or shut down");
		self->publishControl(true);
	}
	IOLockUnlock(self->lock);
	return kIOReturnSuccess;                    // returnValue stays 0: no extra time needed
}

// MARK: - teardown

void NUCFanBridge::stop(IOService *provider) {
	disarm();
	IOLockLock(lock);
	unmapWindow();
	IOLockUnlock(lock);
	IOService::stop(provider);
}

void NUCFanBridge::free() {
	unmapWindow();
	if (lock) {
		IOLockFree(lock);
		lock = nullptr;
	}
	IOService::free();
}
