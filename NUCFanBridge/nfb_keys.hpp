// Publishes F0Md, F0Tg and "FS! " through VirtualSMC. Everything that needs Lilu or VirtualSMC headers is in nfb_keys.cpp.
#pragma once
#include <IOKit/IOService.h>
#include "nfb_smc.hpp"

namespace nfb { namespace keys {
	// Reports progress in the owner's property "SmcKeys". Returns the notifier to remove on stop, or nullptr on failure.
	// After VirtualSMC has accepted the keys it retains the owner for ever, so box must live inside the owner.
	IONotifier *publish(IOService *owner, smc::Mailbox &box);
} }
