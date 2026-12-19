// SPDX-License-Identifier: GPL-3.0-or-later

#include "pages/alioth_panel.h"

#include <algorithm>
#include <bit>
#include <iterator>

#include "components/flat_button.h"
#include "components/setting_card.h"
#include "core/ui_event_guard.h"
#include "core/ui_helpers.h"

namespace gui2_pages {
using gui2_core::ui;
using gui2_core::ui_px;
using gui2_i18n::language_id;

namespace {

struct panel_text {
  const char* title;
  const char* summary;
  const char* hint;
  const char* colors;
  const char* back;
  const char* unavailable;
};

panel_text labels(language_id language) {
  switch (language) {
    case language_id::ZH_CN:
      return {"触控与显示", "检查四角触控、滑动轨迹与屏幕色彩",
              "滑动手指，点亮四角的圆点。\n进入纯色测试后，轻触屏幕切换颜色。",
              "纯色测试", "返回", "诊断未就绪，查看错误"};
    case language_id::ZH_TW:
      return {"觸控與顯示", "檢查四角觸控、滑動軌跡與螢幕色彩",
              "滑動手指，點亮四角的圓點。\n進入純色測試後，輕觸螢幕切換顏色。",
              "純色測試", "返回", "診斷未就緒，查看錯誤"};
    case language_id::RUSSIAN:
      return {"Сенсор и экран", "Проверить углы, движение и цвета",
              "Проведите пальцем по четырём углам.\nВ режиме цветов коснитесь экрана для смены цвета.",
              "Цвета", "Назад", "Ошибка диагностики"};
    default:
      return {"Touch and display", "Check corners, tracking and panel colors",
              "Drag to light up all four corners.\nIn the color test, tap to advance.",
              "Test colors", "Back", "Diagnostics unavailable"};
  }
}

lv_obj_t* surface(lv_obj_t* parent, lv_color_t color, int w, int h) {
  auto* obj = lv_obj_create(parent);
  lv_obj_remove_style_all(obj);
  gui2_core::set_surface_style(obj, color);
  gui2_core::disable_scrolling(obj);
  lv_obj_set_size(obj, w, h);
  lv_obj_set_clickable(obj, false);
  return obj;
}

}  // namespace

const char* alioth_panel::unavailable(language_id language) {
  return labels(language).unavailable;
}

void alioth_panel::add_card(lv_obj_t* parent, language_id language) {
  language_ = language;
  const auto text = labels(language);
  gui2_components::create_setting_card(parent, ui, text.title, text.summary,
      [](lv_event_t* e) {
        if (gui2_core::accept_click(e))
          static_cast<alioth_panel*>(lv_event_get_user_data(e))->open();
      }, this, gui2_core::press_cancel_guard_cb);
}

bool alioth_panel::dismiss() {
  if (!root_) return false;
  lv_obj_delete(root_);
  return true;
}

void alioth_panel::open() {
  if (root_) return;
  const auto text = labels(language_);
  hits_ = color_ = 0;
  // Stay below the screen lock, but cover the status bar and bottom navigation.
  root_ = surface(lv_screen_active(), ui.background, ui.width, ui.height);
  lv_obj_set_clickable(root_, true);
  lv_obj_set_press_lock(root_, true);
  lv_obj_add_event_cb(root_, [](lv_event_t* e) {
    auto& panel = *static_cast<alioth_panel*>(lv_event_get_user_data(e));
    if (lv_event_get_code(e) == LV_EVENT_DELETE) {
      panel.root_ = panel.pattern_ = nullptr;
      return;
    }
    if (lv_event_get_code(e) == LV_EVENT_PRESSED) {
      panel.count_ = 0;
      panel.last_ = {-1, -1};
    } else if (lv_event_get_code(e) != LV_EVENT_PRESSING) {
      return;
    }
    auto* input = lv_event_get_indev(e);
    if (!input) input = lv_indev_active();
    if (input) {
      lv_point_t point;
      lv_indev_get_point(input, &point);
      panel.track(point);
    }
  }, LV_EVENT_ALL, this);

  const int radius = ui_px(75);
  for (unsigned i = 0; i < std::size(targets_); ++i) {
    auto* dot = targets_[i] = surface(root_, ui.accent_surface, 2 * radius, 2 * radius);
    lv_obj_set_pos(dot, i & 1 ? ui.width - 2 * radius : 0, i & 2 ? ui.height - 2 * radius : 0);
    lv_obj_set_style_radius(dot, LV_RADIUS_CIRCLE, LV_PART_MAIN);
    lv_obj_set_style_border_width(dot, ui_px(5), LV_PART_MAIN);
    lv_obj_set_style_border_color(dot, ui.accent, LV_PART_MAIN);
  }

  auto* body = surface(root_, ui.background, ui.content_width, LV_SIZE_CONTENT);
  lv_obj_set_style_pad_row(body, ui.card_gap, LV_PART_MAIN);
  lv_obj_set_flex_flow(body, LV_FLEX_FLOW_COLUMN);
  lv_obj_set_flex_align(body, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
  lv_obj_center(body);
  auto label = [&](const char* str, const lv_font_t* font, lv_color_t color) {
    auto* line = lv_label_create(body);
    lv_obj_set_width(line, ui.content_width);
    lv_obj_set_style_text_align(line, LV_TEXT_ALIGN_CENTER, LV_PART_MAIN);
    lv_obj_set_style_text_color(line, color, LV_PART_MAIN);
    lv_obj_set_style_text_font(line, font, LV_PART_MAIN);
    lv_label_set_text(line, str);
    return line;
  };
  label(text.title, ui.text_font, ui.primary_text);
  coordinates_ = label("", ui.text_font, ui.accent);
  lv_label_set_text_fmt(coordinates_, "%d × %d    ·    0 / 4", ui.width, ui.height);
  label(text.hint, ui.status_font, ui.secondary_text);
  auto* row = gui2_components::create_flat_button_row(body, ui, text.back, nullptr,
      text.colors, nullptr, gui2_core::press_cancel_guard_cb);
  lv_obj_set_clickable(row, false);
  lv_obj_add_event_cb(lv_obj_get_child(row, 0), [](lv_event_t* e) {
    if (gui2_core::accept_click(e))
      static_cast<alioth_panel*>(lv_event_get_user_data(e))->dismiss();
  }, LV_EVENT_CLICKED, this);
  lv_obj_add_event_cb(lv_obj_get_child(row, 1), [](lv_event_t* e) {
    if (gui2_core::accept_click(e))
      static_cast<alioth_panel*>(lv_event_get_user_data(e))->advance_color();
  }, LV_EVENT_CLICKED, this);

  trail_ = lv_line_create(root_);
  lv_obj_set_size(trail_, ui.width, ui.height);
  lv_obj_set_clickable(trail_, false);
  lv_obj_set_style_line_color(trail_, ui.accent, LV_PART_MAIN);
  lv_obj_set_style_line_width(trail_, ui_px(6), LV_PART_MAIN);
  lv_obj_set_style_line_rounded(trail_, true, LV_PART_MAIN);
  const int size = ui_px(90);
  cursor_ = surface(root_, ui.accent, size, size);
  lv_obj_set_style_bg_opa(cursor_, LV_OPA_30, LV_PART_MAIN);
  lv_obj_set_style_border_color(cursor_, ui.accent, LV_PART_MAIN);
  lv_obj_set_style_border_width(cursor_, ui_px(4), LV_PART_MAIN);
  lv_obj_set_style_radius(cursor_, LV_RADIUS_CIRCLE, LV_PART_MAIN);
  lv_obj_set_hidden(cursor_, true);
}

void alioth_panel::track(lv_point_t point) {
  if (point.x == last_.x && point.y == last_.y) return;
  last_ = point;
  if (count_ == std::size(points_)) {
    std::move(points_ + 1, points_ + count_, points_);
    --count_;
  }
  points_[count_++] = lv_point_to_precise(&point);
  lv_line_set_points(trail_, points_, count_ < 2 ? 0 : count_);
  const int radius = ui_px(75);
  for (unsigned i = 0; i < std::size(targets_); ++i) {
    const int dx = point.x - (i & 1 ? ui.width - radius : radius);
    const int dy = point.y - (i & 2 ? ui.height - radius : radius);
    if (!(hits_ & (1u << i)) && dx * dx + dy * dy <= radius * radius) {
      hits_ |= 1u << i;
      lv_obj_set_style_bg_color(targets_[i], ui.success, LV_PART_MAIN);
      lv_obj_set_style_border_color(targets_[i], ui.success, LV_PART_MAIN);
    }
  }
  lv_label_set_text_fmt(coordinates_, "X %d    Y %d    ·    %d / 4",
                        point.x, point.y, std::popcount(hits_));
  lv_obj_set_pos(cursor_, point.x - lv_obj_get_width(cursor_) / 2,
                 point.y - lv_obj_get_height(cursor_) / 2);
  lv_obj_set_hidden(cursor_, false);
}

void alioth_panel::advance_color() {
  // Manual changes only. Never cycle the display on a timer.
  constexpr uint32_t colors[] = {0xff0000, 0x00ff00, 0x0000ff, 0xffffff, 0x000000};
  if (!pattern_) {
    pattern_ = surface(root_, ui.background, ui.width, ui.height);
    lv_obj_set_clickable(pattern_, true);
    // Leave the solid field automatically if touch input stops responding.
    lv_obj_add_event_cb(pattern_, [](lv_event_t* e) {
      auto& panel = *static_cast<alioth_panel*>(lv_event_get_user_data(e));
      panel.pattern_ = nullptr;
      panel.color_ = 0;
    }, LV_EVENT_DELETE, this);
    lv_obj_delete_delayed(pattern_, 30000);
    lv_obj_add_event_cb(pattern_, [](lv_event_t* e) {
      static_cast<alioth_panel*>(lv_event_get_user_data(e))->advance_color();
    }, LV_EVENT_CLICKED, this);
  }
  if (color_ == std::size(colors)) {
    lv_obj_delete(pattern_);
    return;
  }
  lv_obj_set_style_bg_color(pattern_, lv_color_hex(colors[color_++]), LV_PART_MAIN);
}

}  // namespace gui2_pages
