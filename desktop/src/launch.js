const QUICK_ASK_FLAG = '--quick-ask';
const HIDDEN_FLAG = '--hidden';

function parseLaunchArgs(argv) {
  const args = Array.isArray(argv) ? argv : [];
  return { quickAsk: args.includes(QUICK_ASK_FLAG), hidden: args.includes(HIDDEN_FLAG) };
}

function isHiddenLaunch({ argv, platform, app }) {
  if (parseLaunchArgs(argv).hidden) return true;
  return platform === 'darwin' && app.getLoginItemSettings().wasOpenedAtLogin === true;
}

module.exports = { parseLaunchArgs, isHiddenLaunch, QUICK_ASK_FLAG, HIDDEN_FLAG };
