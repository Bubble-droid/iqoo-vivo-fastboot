#!/system/bin/sh
# KernelSU module installer script: stage the Xposed APK for Vector.
#
# KernelSU extracts the zip to the module directory before running this, so
# $MODDIR contains module.apk, module.prop and customize.sh.

ui_print "- Installing PD2172F auto brightness fix"
ui_print "- Xposed module APK: $MODDIR/module.apk"
ui_print "- Enable it in Vector and set the scope to Android System (system_server)"
set_perm "$MODDIR/module.apk" 0 0 0644
