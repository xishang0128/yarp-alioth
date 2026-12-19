# SPDX-License-Identifier: Apache-2.0
# Adapted for YARP and Redmi K40. See NOTICE.
$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/base.mk)
$(call inherit-product, device/xiaomi/alioth/device.mk)
$(call inherit-product, vendor/twrp/config/common.mk)

PRODUCT_NAME := twrp_alioth
PRODUCT_DEVICE := alioth
PRODUCT_PLATFORM := kona
PRODUCT_BRAND := Xiaomi
PRODUCT_MANUFACTURER := Xiaomi
PRODUCT_MODEL := Redmi K40
