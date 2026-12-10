"""
真实 LLM 客户端（纯 requests，不依赖 openai SDK）
- 启动时自动解析项目根目录的 .env，读取 DEEPSEEK_API_KEY / BASE_URL / MODEL
- 调用 DeepSeek 的 OpenAI 兼容接口 /chat/completions
- 支持 JSON 输出模式，便于结构化归因
"""

import json
import os
from pathlib import Path

import requests


def load_dotenv(env_path=None):
    """极简 .env 解析：KEY=VALUE，忽略注释与空行；不覆盖已存在的环境变量。"""
    if env_path is None:
        env_path = Path(__file__).resolve().parent / ".env"
    if not Path(env_path).exists():
        return
    for raw_line in Path(env_path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


class LLMClient:
    def __init__(self):
        load_dotenv()
        self.api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
        if not self.api_key or self.api_key.startswith("sk-在这里"):
            raise ValueError(
                "未配置 DEEPSEEK_API_KEY，请在项目根目录 .env 中填入真实 key。"
            )
        self.base_url = os.getenv(
            "DEEPSEEK_BASE_URL", "https://api.deepseek.com"
        ).rstrip("/")
        self.model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

    def chat(self, messages, temperature=0.1, max_tokens=600, json_mode=False):
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        response = requests.post(url, headers=headers, json=body, timeout=60)
        response.raise_for_status()
        data = response.json()
        return data["choices"][0]["message"]["content"]

    def chat_json(self, messages, max_tokens=600):
        """要求模型输出 JSON 并解析为 dict。"""
        raw = self.chat(messages, max_tokens=max_tokens, json_mode=True)
        return json.loads(raw)
