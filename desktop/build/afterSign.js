'use strict';

const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const AD_HOC_IDENTITY = '-';
const THIN_MACH_O_MAGICS = new Set(['feedface', 'feedfacf', 'cefaedfe', 'cffaedfe']);
const FAT_MACH_O_MAGICS = new Set(['cafebabe', 'cafebabf']);
const MAX_FAT_ARCHITECTURES = 30;
const BUNDLE_SUFFIXES = ['.app', '.framework'];
const MAGIC_BYTES = 4;
const HEADER_BYTES = 8;
const ENTITLEMENTS = path.join(__dirname, 'entitlements.mac.plist');

function isFatMachO(header) {
  if (header.length < HEADER_BYTES || !FAT_MACH_O_MAGICS.has(header.subarray(0, MAGIC_BYTES).toString('hex'))) return false;
  const architectures = header.readUInt32BE(MAGIC_BYTES);
  return architectures >= 1 && architectures <= MAX_FAT_ARCHITECTURES;
}

function isMachO(header) {
  if (header.length < MAGIC_BYTES) return false;
  return THIN_MACH_O_MAGICS.has(header.subarray(0, MAGIC_BYTES).toString('hex')) || isFatMachO(header);
}

function isBundle(file) {
  return BUNDLE_SUFFIXES.some((suffix) => file.endsWith(suffix));
}

function depth(file) {
  return file.split(path.sep).length;
}

function deepestFirst(files) {
  return [...files].sort((a, b) => depth(b) - depth(a) || a.localeCompare(b));
}

function readHeader(file) {
  const handle = fs.openSync(file, 'r');
  try {
    const buffer = Buffer.alloc(HEADER_BYTES);
    const read = fs.readSync(handle, buffer, 0, HEADER_BYTES, 0);
    return buffer.subarray(0, read);
  } finally {
    fs.closeSync(handle);
  }
}

function walk(folder, found = { machO: [], bundles: [] }) {
  for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
    const full = path.join(folder, entry.name);
    if (entry.isSymbolicLink()) continue;
    if (entry.isDirectory()) {
      if (isBundle(full)) found.bundles.push(full);
      walk(full, found);
    } else if (entry.isFile() && isMachO(readHeader(full))) {
      found.machO.push(full);
    }
  }
  return found;
}

function codesignArgs(target, entitlements = ENTITLEMENTS) {
  return ['--force', '--sign', AD_HOC_IDENTITY, '--timestamp=none', '--options', 'runtime', '--entitlements', entitlements, target];
}

function signingOrder(appPath) {
  const { machO, bundles } = walk(appPath);
  return [...deepestFirst(machO), ...deepestFirst(bundles), appPath];
}

function buildOptions(context) {
  return context.packager?.platformSpecificBuildOptions ?? {};
}

function usesAdHocSigning(context) {
  return buildOptions(context).identity === null;
}

function shouldSign(context, platform = process.platform) {
  return context.electronPlatformName === 'darwin' && platform === 'darwin' && usesAdHocSigning(context);
}

function entitlementsFor(context) {
  const configured = buildOptions(context).entitlements;
  return configured ? path.resolve(context.packager.projectDir, configured) : ENTITLEMENTS;
}

function signAll(appPath, entitlements = ENTITLEMENTS, run = (args) => execFileSync('codesign', args, { stdio: 'inherit' })) {
  const order = signingOrder(appPath);
  for (const target of order) run(codesignArgs(target, entitlements));
  return order;
}

async function adHocSign(context, platform = process.platform) {
  if (!shouldSign(context, platform)) return;
  const appPath = path.join(context.appOutDir, `${context.packager.appInfo.productFilename}.app`);
  signAll(appPath, entitlementsFor(context));
}

module.exports = adHocSign;
module.exports.default = adHocSign;
module.exports.isMachO = isMachO;
module.exports.deepestFirst = deepestFirst;
module.exports.codesignArgs = codesignArgs;
module.exports.signingOrder = signingOrder;
module.exports.shouldSign = shouldSign;
module.exports.signAll = signAll;
module.exports.entitlementsFor = entitlementsFor;
