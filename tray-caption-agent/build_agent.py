"""에이전트 exe 빌드 (PyInstaller). Windows/Linux 공통. 사용: python build_agent.py
- ui/ (설정 화면), models/ (OCR 모델, 없으면 내려받음), rapidocr 설정 파일을 exe 에 포함한다."""
import os
import subprocess
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # Windows 러너(cp1252)에서도 한글 로그가 깨지지 않게
except Exception:
    pass
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sep = os.pathsep
win = sys.platform.startswith("win")

import rapidocr  # noqa: E402

from ocr_engine import download_models  # noqa: E402

download_models(print, HERE / "models")          # 이미 있으면 건너뜀
rd = Path(rapidocr.__file__).parent
args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--name=TrayCaptionAgent",
        f"--add-data={HERE / 'ui'}{sep}ui", f"--add-data={HERE / 'models'}{sep}models",
        f"--add-data={rd / 'config.yaml'}{sep}rapidocr", f"--add-data={rd / 'default_models.yaml'}{sep}rapidocr",
        "--collect-submodules=rapidocr", "--exclude-module=torch", "--exclude-module=tensorflow",
        "--exclude-module=matplotlib", "--exclude-module=scipy"]
if (HERE / "ko_vocab.json").exists():           # 한국어 띄어쓰기·교정 사전 (korean_corrector.py 가 _MEIPASS 에서 읽는다)
    args.append(f"--add-data={HERE / 'ko_vocab.json'}{sep}.")
if (HERE / "ai_default.key").exists():            # CI 가 GitHub Secret(GEMINI_API_KEY)에서 만든 기본 AI 키 (없으면 키 없이 빌드)
    args.append(f"--add-data={HERE / 'ai_default.key'}{sep}.")
    print("AI 기본 키를 설치 파일에 포함합니다 (값은 출력하지 않음)")
if win:
    args += ["--windowed", f"--icon={HERE.parent / 'installer' / 'icon.ico'}", "--hidden-import=win32timezone",
             "--hidden-import=pythoncom", "--hidden-import=win32com.client"]
args += [str(HERE / "main.py")]
print(" ".join(args))
sys.exit(subprocess.call(args, cwd=HERE))
