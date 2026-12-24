#!/bin/bash
set -euo pipefail

# Usage:
#   TEAM_ID=ABCDE12345 BUNDLE_ID=com.firdawis0402.linkup ./build_ipa_macos.sh
#
# Requirements:
#   - macOS with Xcode 15 or newer installed and signed in to your Apple ID
#   - An Apple ID Personal Team (free, 7-day provisioning) or Apple Developer Program team
#   - An iPhone connected or registered for development, or a registered device UDID

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "错误：生成 IPA 必须在 macOS 上使用 Xcode 执行。" >&2
  exit 1
fi

TEAM_ID="${TEAM_ID:-}"
BUNDLE_ID="${BUNDLE_ID:-com.firdawis0402.linkup}"
METHOD="${METHOD:-development}"

if [[ -z "$TEAM_ID" ]]; then
  echo "请先设置 Apple Team ID，例如：" >&2
  echo "  TEAM_ID=ABCDE12345 BUNDLE_ID=com.firdawis0402.linkup ./build_ipa_macos.sh" >&2
  exit 1
fi

cd "$(dirname "$0")"
rm -rf build
mkdir -p build

xcodebuild \
  -project LinkUp.xcodeproj \
  -scheme LinkUp \
  -configuration Release \
  -sdk iphoneos \
  -destination "generic/platform=iOS" \
  -archivePath "$PWD/build/LinkUp.xcarchive" \
  DEVELOPMENT_TEAM="$TEAM_ID" \
  PRODUCT_BUNDLE_IDENTIFIER="$BUNDLE_ID" \
  CODE_SIGN_STYLE=Automatic \
  -allowProvisioningUpdates \
  archive

cat > build/ExportOptions.plist <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>method</key><string>${METHOD}</string>
  <key>signingStyle</key><string>automatic</string>
  <key>teamID</key><string>${TEAM_ID}</string>
  <key>stripSwiftSymbols</key><true/>
  <key>compileBitcode</key><false/>
  <key>destination</key><string>export</string>
</dict>
</plist>
EOF

xcodebuild \
  -exportArchive \
  -archivePath "$PWD/build/LinkUp.xcarchive" \
  -exportPath "$PWD/build/ipa" \
  -exportOptionsPlist "$PWD/build/ExportOptions.plist" \
  -allowProvisioningUpdates

echo "完成：$(find "$PWD/build/ipa" -name '*.ipa' -print -quit)"
