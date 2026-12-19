// SPDX-License-Identifier: GPL-3.0-or-later

#pragma once

#include <atomic>
#include <thread>

#include "gui2/backend/reboot_backend.h"
#include "gui2/backend/startup_backend.h"

namespace alioth {

inline constexpr char kReadyPath[] = "/tmp/recovery/yarp-alioth.ready";

class startup final : public gui2_backend::startup_backend {
 public:
  ~startup() override { finish(); }
  void start() override { worker_ = std::thread(&startup::run, this); }
  void finish() override {
    if (worker_.joinable()) worker_.join();
  }
  gui2_backend::startup_status status() override { return {.step = step_.load()}; }
  std::string device_label() override { return "alioth · Redmi K40"; }
  bool can_hide_system_read_only() override { return false; }
  void answer_system_read_only(bool, bool) override {}
  void finish_decrypt() override {}

 private:
  void run();

  std::thread worker_;
  std::atomic<gui2_backend::startup_step> step_{gui2_backend::startup_step::PARTITIONS};
};

class power final : public gui2_backend::reboot_backend {
 public:
  const gui2_backend::reboot_capabilities& capabilities() const override { return caps_; }
  bool request_reboot(gui2_backend::reboot_target target) override;
  bool apply() const;

  std::string active_slot() const override { return {}; }
  bool set_active_slot(gui2_backend::boot_slot) override { return false; }
  bool usb_fastboot() const override { return false; }
  void set_usb_fastboot(bool) override {}
  bool os_installed() const override { return false; }

 private:
  const gui2_backend::reboot_capabilities caps_{.system = true, .power_off = true, .bootloader = true};
  const char* command_ = nullptr;
};

}  // namespace alioth
