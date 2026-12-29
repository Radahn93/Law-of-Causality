#include <VirtualSMCSDK/kern_vsmcapi.hpp>
#include "nfb_keys.hpp"

// Wanted by the logging macros in the Lilu headers.
bool ADDPR(debugEnabled) = false;
uint32_t ADDPR(debugPrintDelay) = 0;

using nfb::smc::Mailbox;

// VirtualSMC may call these with a spin lock held: only the lock-free Mailbox may be touched here.
struct NFBModeKey : VirtualSMCValue {                   // F0Md, ui8: 0 = automatic, 1 = manual
	Mailbox &box;
	explicit NFBModeKey(Mailbox &b) : box(b) {}
	SMC_RESULT readAccess() override { data[0] = box.manual(); return SmcSuccess; }
	SMC_RESULT update(const SMC_DATA *src) override { box.setManual(src[0] == 1); return SmcSuccess; }
};

struct NFBTargetKey : VirtualSMCValue {                 // F0Tg, fpe2: RPM
	Mailbox &box;
	explicit NFBTargetKey(Mailbox &b) : box(b) {}
	SMC_RESULT readAccess() override { nfb::smc::toFpe2(box.target(), data); return SmcSuccess; }
	SMC_RESULT update(const SMC_DATA *src) override { box.setTarget(nfb::smc::fromFpe2(src)); return SmcSuccess; }
};

struct NFBForceKey : VirtualSMCValue {                  // "FS! ", ui16: bit 0 = fan 0 is manual (older interface)
	Mailbox &box;
	explicit NFBForceKey(Mailbox &b) : box(b) {}
	SMC_RESULT readAccess() override { data[0] = 0; data[1] = box.manual(); return SmcSuccess; }
	SMC_RESULT update(const SMC_DATA *src) override { box.setManual(src[1] & 1); return SmcSuccess; }
};

static VirtualSMCAPI::Plugin *plugin;                   // never freed: VirtualSMC keeps using it
static bool submitted;

static bool onVirtualSmc(void *target, void *, IOService *vsmc, IONotifier *) {
	auto owner = static_cast<IOService *>(target);
	if (!vsmc || submitted)
		return false;
	IOReturn r = vsmc->callPlatformFunction(VirtualSMCAPI::SubmitPlugin, true, owner, plugin, nullptr, nullptr);
	if (r == kIOReturnUnsupported)
		return false;                                   // a real SMC device, not VirtualSMC
	submitted = r == kIOReturnSuccess;
	owner->setProperty("SmcKeys", submitted ? "registered" : "refused by VirtualSMC");
	IOLog("NUCFanBridge: SMC keys: 0x%x\n", r);
	return submitted;
}

IONotifier *nfb::keys::publish(IOService *owner, Mailbox &box) {
	constexpr SMC_KEY F0Md = SMC_MAKE_IDENTIFIER('F', '0', 'M', 'd');
	constexpr SMC_KEY F0Tg = SMC_MAKE_IDENTIFIER('F', '0', 'T', 'g');
	constexpr SMC_KEY FS   = SMC_MAKE_IDENTIFIER('F', 'S', '!', ' ');
	constexpr SMC_KEY_ATTRIBUTES rw = SMC_KEY_ATTRIBUTE_READ | SMC_KEY_ATTRIBUTE_WRITE;
	const SMC_DATA zero[2] {};

	IONotifier *notifier = nullptr;
	owner->setProperty("SmcKeys", "waiting for VirtualSMC");
	if (!plugin)
		plugin = new VirtualSMCAPI::Plugin {xStringify(PRODUCT_NAME), parseModuleVersion(xStringify(MODULE_VERSION)), VirtualSMCAPI::Version, {}, {}};
	// VirtualSMC searches by bisection, so the keys must be added in order.
	if (plugin && plugin->data.size() == 0 &&
	    VirtualSMCKeyValue::compare(F0Md, F0Tg) < 0 && VirtualSMCKeyValue::compare(F0Tg, FS) < 0 &&
	    VirtualSMCAPI::addKey(F0Md, plugin->data, VirtualSMCAPI::valueWithData(zero, 1, SmcKeyTypeUint8, new NFBModeKey(box), rw)) &&
	    VirtualSMCAPI::addKey(F0Tg, plugin->data, VirtualSMCAPI::valueWithData(zero, 2, SmcKeyTypeFpe2, new NFBTargetKey(box), rw)) &&
	    VirtualSMCAPI::addKey(FS, plugin->data, VirtualSMCAPI::valueWithData(zero, 2, SmcKeyTypeUint16, new NFBForceKey(box), rw)))
		notifier = VirtualSMCAPI::registerHandler(onVirtualSmc, owner);
	if (!notifier)
		owner->setProperty("SmcKeys", "could not be created");
	return notifier;
}
