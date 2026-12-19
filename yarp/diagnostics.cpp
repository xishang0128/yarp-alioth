// SPDX-License-Identifier: GPL-3.0-or-later

#include "diagnostics.h"

#include <android-base/file.h>
#include <android-base/properties.h>
#include <sys/stat.h>

#include <iterator>
#include <set>

#include "data.hpp"
#include "fstab/fstab_parser.hpp"
#include "gui2/console/stdio_adapter.h"
#include "partitions.hpp"
#include "twcommon.h"
#include "twrp_functions.hpp"

namespace alioth {

// Parse the ramdisk tables without registering, unlocking or mounting partitions.
static bool check_diagnostic_partitions() {
  const auto suffix = PartitionManager.GetActiveSlotSuffix();
  if (suffix != "_a" && suffix != "_b") {
    LOGERR("Missing or unknown active slot.\n");
    return false;
  }
  const auto table = twrp::fstab::ParseFstabFromFile("/etc/recovery.fstab");
  const auto flags = twrp::fstab::ParseTwrpFlagsFromFile("/etc/twrp.flags");
  constexpr struct {
    const char* name;
    uint64_t bytes;
  } nodes[] = {{"boot", 192ULL << 20}, {"vendor_boot", 96ULL << 20}, {"dtbo", 32ULL << 20}};
  for (const auto* parsed : {&table, &flags}) {
    if (parsed->skipped_lines || parsed->unknown_flags ||
        parsed->fstab.size() != std::size(nodes)) return false;
  }
  std::set<dev_t> seen;
  for (size_t i = 0; i < std::size(nodes); ++i) {
    const std::string mount = std::string("/") + nodes[i].name;
    const std::string base = "/dev/block/by-name" + mount;
    for (const auto* entry : {&table.fstab[i], &flags.fstab[i]}) {
      if (entry->mount_point != mount || entry->blk_device != base ||
          !entry->blk_device2.empty() || entry->fs_type != "emmc" ||
          !entry->fs_mgr_flags.slot_select || entry->fs_mgr_flags.logical) return false;
    }
    if (table.fstab[i].raw_mnt_flags != "defaults" ||
        table.fstab[i].raw_fsmgr_flags != "slotselect") return false;
    // The generic parser accepts missing and malformed boolean fields as defaults.
    if (flags.fstab[i].twrp_flags.raw_flags !=
        "slotselect;flashimg=0;canbewiped=0;wipeingui=0;backup=0") return false;
    const auto path = base + suffix;
    struct stat node {};
    if (stat(path.c_str(), &node) || !S_ISBLK(node.st_mode) ||
        !seen.insert(node.st_rdev).second) {
      LOGERR("Missing or duplicate block device %s\n", path.c_str());
      return false;
    }
    const auto bytes = TWFunc::GetBlockSizeByIoctl(path.c_str());
    gui_print("%s%s  %llu bytes\n", nodes[i].name, suffix.c_str(),
              static_cast<unsigned long long>(bytes));
    if (bytes != nodes[i].bytes) {
      LOGERR("Unexpected block size for %s\n", path.c_str());
      return false;
    }
  }
  return DataManager::SetValue("tw_active_slot", PartitionManager.GetActiveSlotDisplay()) == 0;
}

void startup::run() {
  const bool layout_ok = check_diagnostic_partitions();
  step_ = gui2_backend::startup_step::SETTINGS;
  DataManager::UpdateTimezoneEnvironment();
  TWFunc::CheckSelinuxSupport();

  // On failure the UI still provides the log and the power menu.
  if (!layout_ok) {
    LOGERR("Invalid diagnostic partition layout or active slot.\n");
  } else if (!android::base::WriteStringToFile("alioth-yarp-diag-v2\n", kReadyPath)) {
    LOGERR("Cannot publish diagnostic readiness.\n");
  } else {
    DataManager::SetValue("tw_alioth_ready", 1);
  }
  step_ = gui2_backend::startup_step::DONE;
}

bool power::request_reboot(gui2_backend::reboot_target target) {
  using gui2_backend::reboot_target;
  switch (target) {
    case reboot_target::SYSTEM: command_ = "reboot,"; break;
    case reboot_target::BOOTLOADER: command_ = "reboot,bootloader"; break;
    case reboot_target::POWER_OFF: command_ = "shutdown,"; break;
    default: return false;
  }
  return true;
}

// Only run after a clean GUI shutdown, without generic recovery reboot hooks.
bool power::apply() const {
  return !command_ || android::base::SetProperty("sys.powerctl", command_);
}

}  // namespace alioth
