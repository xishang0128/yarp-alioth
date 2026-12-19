// SPDX-License-Identifier: GPL-3.0-or-later

#pragma once

#include "core/ui_metrics.h"
#include "i18n/i18n.h"

namespace gui2_pages {

// The overlay belongs to the home page. No device files or input grabs are needed.
class alioth_panel {
 public:
  static const char* unavailable(gui2_i18n::language_id language);
  void add_card(lv_obj_t* parent, gui2_i18n::language_id language);
  bool dismiss();

 private:
  void open();
  void track(lv_point_t point);
  void advance_color();

  gui2_i18n::language_id language_ = gui2_i18n::language_id::ENGLISH;
  lv_obj_t* root_ = nullptr;
  lv_obj_t* pattern_ = nullptr;
  lv_obj_t* coordinates_ = nullptr;
  lv_obj_t* cursor_ = nullptr;
  lv_obj_t* trail_ = nullptr;
  lv_point_precise_t points_[64] = {};
  unsigned count_ = 0;
  lv_obj_t* targets_[4] = {};
  lv_point_t last_ = {-1, -1};
  unsigned hits_ = 0;
  unsigned color_ = 0;
};

}  // namespace gui2_pages
