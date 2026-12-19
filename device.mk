# SPDX-License-Identifier: Apache-2.0
# Adapted for YARP diagnostic builds. See NOTICE.
PRODUCT_SHIPPING_API_LEVEL := 30
PRODUCT_USE_DYNAMIC_PARTITIONS := true
$(call inherit-product, $(SRC_TARGET_DIR)/product/virtual_ab_ota.mk)
PRODUCT_BUILD_SUPER_PARTITION := false
