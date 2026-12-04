# -*- coding: utf-8 -*-
"""在 Godot 4.6 headless 下运行 GDScript 自检脚本的公共辅助。

约定：自检脚本把自己计算出的 ``RESULT ok=N fail=M`` 写到标准输出并以 0 / 非 0 退出；
run() 返回退出码、完整输出，以及按 GODOT_NOISE 提取出的报错行（ERROR / WARNING / 脚本错误）。
"""
import glob
import os
import re
import shutil
import subprocess


def find_godot_exe():
    """自动探测本机 Godot 4 控制台可执行文件（优先 GODOT_EXE 环境变量，其次系统 PATH）。"""
    env_exe = os.environ.get('GODOT_EXE', '').strip().strip('"')
    if env_exe and os.path.isfile(env_exe):
        return env_exe

    for name in (
        'godot4_console',
        'godot4',
        'godot_console',
        'godot',
        'Godot_v4.7-stable_win64_console.exe',
        'Godot_v4.6-stable_win64_console.exe',
        'Godot_v4.5-stable_win64_console.exe',
        'Godot_v4.4-stable_win64_console.exe',
    ):
        found = shutil.which(name)
        if found:
            return found

    # 扫描 PATH 中包含 godot 的可执行文件（优先带 console 的版本）
    console_hits = []
    gui_hits = []
    for folder in os.environ.get('PATH', '').split(os.pathsep):
        folder = folder.strip().strip('"')
        if not folder or not os.path.isdir(folder):
            continue
        for cand in glob.glob(os.path.join(folder, '*[Gg]odot*.exe')):
            if 'console' in os.path.basename(cand).lower():
                console_hits.append(cand)
            else:
                gui_hits.append(cand)
    if console_hits:
        return sorted(console_hits, reverse=True)[0]
    if gui_hits:
        return sorted(gui_hits, reverse=True)[0]
    return ''


DEFAULT_GODOT = find_godot_exe()
RUN_TIMEOUT = 180
GODOT_NOISE = re.compile(r'^\s*(SCRIPT ERROR|ERROR|WARNING)\b|Parse Error|GDScript backtrace|^\s+at:\s', re.M)
RESULT_LINE = re.compile(r'^RESULT ok=(\d+) fail=(\d+)', re.M)

PROJECT_FILE = '''config_version=5

[application]

config/name="%s"
config/features=PackedStringArray("4.6", "GL Compatibility")

[rendering]

renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
'''

# 自检脚本的公共骨架（把 __BODY__ 换成具体断言，用 check_script() 生成）：断言计数与自检。
# 骨架自带断言逻辑的自检，具体断言通常在首帧之后才运行（autoload 此时已就绪）。
CHECK_TEMPLATE = '''extends SceneTree

var checks := 0
var fails := 0
var silent := false

func expect(actual, wanted, label):
	checks += 1
	if actual != wanted:
		fails += 1
		if fails <= 15 and not silent:
			print("FAIL ", label, ": got ", JSON.stringify(str(actual)).left(200), " want ", JSON.stringify(str(wanted)).left(200))

func expect_true(condition, label):
	expect(condition, true, label)

func finish():
	print("RESULT ok=%d fail=%d" % [checks - fails, fails])
	quit(1 if fails > 0 else 0)

func _sanity():
	# 自检：断言逻辑必须真的会判不相等，否则后面的通过可能是假阳性
	silent = true
	expect("a", "b", "sanity")
	silent = false
	if fails != 1:
		print("SANITY_BROKEN")
		quit(3)
		return false
	fails = 0
	checks = 0
	return true

__BODY__
'''


def check_script(body):
    """把具体断言（函数定义等）填进公共骨架，返回完整的 check.gd 源码。"""
    return CHECK_TEMPLATE.replace('__BODY__', body.rstrip())


class RunResult:
    __slots__ = ('code', 'output', 'noise', 'ok', 'failed', 'timed_out')

    def __init__(self, code, output, noise, ok, failed, timed_out):
        self.code = code
        self.output = output
        self.noise = noise
        self.ok = ok
        self.failed = failed
        self.timed_out = timed_out

    @property
    def passed(self):
        return self.code == 0 and self.failed == 0 and not self.noise and self.ok > 0 and not self.timed_out


def write_project(project_dir, name):
    """写入最小化的 project.godot；config/name 决定 user:// 目录，用独立名字避免碰到真实存档。"""
    os.makedirs(project_dir, exist_ok=True)
    path = os.path.join(project_dir, 'project.godot')
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(PROJECT_FILE % name)
    return path


def write_script(project_dir, name, body):
    path = os.path.join(project_dir, name)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(body)
    return path


def check_version(godot):
    """返回 Godot 的版本串；不是 4.6 时抛 RuntimeError。"""
    version = subprocess.run([godot, '--version'], capture_output=True, timeout=RUN_TIMEOUT).stdout.decode(errors='replace').strip()
    if not version.startswith('4.6.'):
        raise RuntimeError('需要 Godot 4.6，实际为 %s' % version)
    return version


def kill_tree(process):
    if os.name == 'nt':  # 控制台版 Godot 会再拉起真正的引擎进程，需要整棵进程树结束
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
    else:
        process.kill()


def run(godot, project_dir, script='check.gd', extra=(), timeout=RUN_TIMEOUT):
    """在 project_dir 里以 headless 方式运行 script，返回 RunResult。超时视为失败。"""
    command = [godot, '--headless', '--path', project_dir, '-s', script, '--quit-after', '3600'] + list(extra)
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        raw, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(process)
        output = 'Godot 超过 %d 秒未退出' % timeout
        return RunResult(-1, output, [output], 0, 0, True)
    output = raw.decode('utf-8', errors='replace')
    result = RESULT_LINE.search(output)
    ok = int(result.group(1)) if result else 0
    failed = int(result.group(2)) if result else 0
    noise = [line for line in output.splitlines() if GODOT_NOISE.search(line)]
    return RunResult(process.returncode, output, noise, ok, failed, False)


def report(label, result):
    """打印一轮自检的结论行及细节；返回是否通过。失败时附上完整输出便于排查。"""
    print('%s %-34s 断言 %d 通过 / %d 失败，退出码 %d，Godot 报错 %d 条' % (
        '通过' if result.passed else '失败', label, result.ok, result.failed, result.code, len(result.noise)))
    for line in result.noise[:20]:
        print('    ' + line)
    for line in result.output.splitlines():
        if line.startswith(('SHOW ', 'FAIL ')):
            print('    ' + line)
    if not result.passed:
        print(result.output.rstrip()[-3000:])
    return result.passed
