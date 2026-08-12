// Virtual HID gamepad helper for macOS.
//
// Publishes a real HID gamepad through IOHIDUserDevice, then relays fixed-size
// input reports read from stdin. The Python receiver spawns this and writes
// packed reports to it, so the privileged surface stays tiny: this file does
// nothing but create a device and forward bytes.
//
// Requires root. macOS gates IOHIDUserDeviceCreateWithProperties behind either
// euid 0 or the restricted com.apple.developer.hid.virtual.device entitlement,
// which Apple grants only on individual application.
//
//   clang -O2 -o vpad vpad.c -framework IOKit -framework CoreFoundation
//
// Report layout on stdin (14 bytes, little-endian), see ../../PROTOCOL.md:
//   [0]     report id, always 1
//   [1..8]  int16 X, Y, Rx, Ry
//   [9]     uint8 Z   (left trigger)
//   [10]    uint8 Rz  (right trigger)
//   [11]    hat in the low nibble, 0x0F = centred
//   [12,13] buttons 1..15, bit 0 = button 1

#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/hidsystem/IOHIDUserDevice.h>
#include <dispatch/dispatch.h>
#include <mach/mach_time.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define REPORT_LEN 14

static const uint8_t kDescriptor[] = {
    0x05, 0x01,        // Usage Page (Generic Desktop)
    0x09, 0x05,        // Usage (Game Pad)
    0xA1, 0x01,        // Collection (Application)
    0x85, 0x01,        //   Report ID (1)
    0x09, 0x01,        //   Usage (Pointer)
    0xA1, 0x00,        //   Collection (Physical)
    0x09, 0x30,        //     Usage (X)
    0x09, 0x31,        //     Usage (Y)
    0x09, 0x33,        //     Usage (Rx)
    0x09, 0x34,        //     Usage (Ry)
    0x16, 0x01, 0x80,  //     Logical Minimum (-32767)
    0x26, 0xFF, 0x7F,  //     Logical Maximum (32767)
    0x75, 0x10,        //     Report Size (16)
    0x95, 0x04,        //     Report Count (4)
    0x81, 0x02,        //     Input (Data,Var,Abs)
    0xC0,              //   End Collection
    0x09, 0x32,        //   Usage (Z)  - left trigger
    0x09, 0x35,        //   Usage (Rz) - right trigger
    0x15, 0x00,        //   Logical Minimum (0)
    0x26, 0xFF, 0x00,  //   Logical Maximum (255)
    0x75, 0x08,        //   Report Size (8)
    0x95, 0x02,        //   Report Count (2)
    0x81, 0x02,        //   Input (Data,Var,Abs)
    0x05, 0x01,        //   Usage Page (Generic Desktop)
    0x09, 0x39,        //   Usage (Hat switch)
    0x15, 0x00, 0x25, 0x07,
    0x35, 0x00, 0x46, 0x3B, 0x01,
    0x65, 0x14,        //   Unit (English rotation, degrees)
    0x75, 0x04, 0x95, 0x01,
    0x81, 0x42,        //   Input (Data,Var,Abs,Null State)
    0x65, 0x00,        //   Unit (None)
    0x75, 0x04, 0x95, 0x01,
    0x81, 0x03,        //   Input (Const) - pad the hat to a full byte
    0x05, 0x09,        //   Usage Page (Button)
    0x19, 0x01, 0x29, 0x0F,
    0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x0F,
    0x81, 0x02,        //   Input (Data,Var,Abs) - 15 buttons
    0x75, 0x01, 0x95, 0x01,
    0x81, 0x03,        //   Input (Const) - pad to two bytes
    0xC0               // End Collection
};

static void put_int(CFMutableDictionaryRef d, CFStringRef key, int value) {
    CFNumberRef n = CFNumberCreate(NULL, kCFNumberIntType, &value);
    CFDictionarySetValue(d, key, n);
    CFRelease(n);
}

int main(void) {
    if (geteuid() != 0) {
        fprintf(stderr,
                "vpad: must run as root. macOS gates virtual HID device creation "
                "behind euid 0 or a restricted Apple entitlement.\n");
        return 2;
    }

    CFMutableDictionaryRef props = CFDictionaryCreateMutable(
        NULL, 0, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    CFDataRef desc = CFDataCreate(NULL, kDescriptor, sizeof(kDescriptor));

    CFDictionarySetValue(props, CFSTR("ReportDescriptor"), desc);
    CFDictionarySetValue(props, CFSTR("Product"), CFSTR("Bluetooth Gamepad Core Broadcaster"));
    CFDictionarySetValue(props, CFSTR("Manufacturer"), CFSTR("BTGC"));
    CFDictionarySetValue(props, CFSTR("Transport"), CFSTR("Virtual"));
    // Xbox 360 ids so SDL, Steam and the GameController framework apply their
    // existing mappings rather than treating this as an unknown device.
    put_int(props, CFSTR("VendorID"), 0x045E);
    put_int(props, CFSTR("ProductID"), 0x028E);
    put_int(props, CFSTR("VersionNumber"), 0x0110);
    put_int(props, CFSTR("PrimaryUsagePage"), 0x01);
    put_int(props, CFSTR("PrimaryUsage"), 0x05);

    IOHIDUserDeviceRef dev = IOHIDUserDeviceCreateWithProperties(NULL, props, 0);
    CFRelease(desc);
    CFRelease(props);

    if (!dev) {
        fprintf(stderr, "vpad: IOHIDUserDeviceCreateWithProperties failed.\n");
        return 3;
    }

    IOHIDUserDeviceSetDispatchQueue(dev, dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0));
    IOHIDUserDeviceActivate(dev);

    // Handshake: the parent waits for this before sending, so a failed create
    // surfaces as a clear error rather than a silent stall.
    printf("READY\n");
    fflush(stdout);

    uint8_t report[REPORT_LEN];
    size_t filled = 0;

    for (;;) {
        ssize_t n = read(STDIN_FILENO, report + filled, REPORT_LEN - filled);
        if (n <= 0) break;  // parent exited
        filled += (size_t)n;
        if (filled < REPORT_LEN) continue;  // short read; wait for the rest
        filled = 0;

        IOReturn r = IOHIDUserDeviceHandleReportWithTimeStamp(
            dev, mach_absolute_time(), report, REPORT_LEN);
        if (r != kIOReturnSuccess) {
            fprintf(stderr, "vpad: handleReport failed 0x%08x\n", r);
        }
    }

    IOHIDUserDeviceCancel(dev);
    CFRelease(dev);
    return 0;
}
