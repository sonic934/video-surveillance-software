import { origin } from "@origin/ci";

origin({
  on: { pull_request: true, push: { branches: ["main"] } },
  jobs: {
    test: {
      timeout: "20m",
      steps: [
        "python3 -m pip install --upgrade pip",
        "python3 -m pip install -r requirements-dev.txt pip-audit",
        "python3 -m pip_audit -r requirements.txt",
        "sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 || true",
        "PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m pytest -q",
      ],
    },
  },
});
