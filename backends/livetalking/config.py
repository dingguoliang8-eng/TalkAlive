###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Streamlined CLI/YAML options for TalkAlive GPU worker
#    - Added QuickTalk engine option and neutral `demo_idle` default avatar
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
###############################################################################

import argparse
import json
import os

try:
    import yaml

    _has_yaml = True
except ImportError:
    _has_yaml = False


def _yaml_to_args(yaml_cfg):
    return {k.replace("-", "_"): v for k, v in yaml_cfg.items()}


def parse_args(argv=None):
    """Parse worker CLI arguments with optional YAML config overrides."""
    parser = argparse.ArgumentParser(description="TalkAlive LiveTalking GPU Worker")

    parser.add_argument(
        "--config",
        "-c",
        type=str,
        default="",
        help="Optional YAML config path",
    )
    parser.add_argument("--fps", type=int, default=25, help="video fps, must be 25")
    parser.add_argument("-l", type=int, default=10)
    parser.add_argument("-m", type=int, default=8)
    parser.add_argument("-r", type=int, default=10)
    parser.add_argument(
        "--no_watermark",
        action="store_true",
        help="disable the LiveTalking watermark in rendered video frames",
    )

    parser.add_argument(
        "--model",
        type=str,
        default="musetalk",
        help="avatar model: musetalk/quicktalk/wav2lip",
    )
    parser.add_argument(
        "--avatar_id",
        type=str,
        default="demo_idle",
        help="default avatar id under data/avatars",
    )
    parser.add_argument("--batch_size", type=int, default=8, help="infer batch size")
    parser.add_argument("--customvideo_config", type=str, default="", help="custom action json")

    parser.add_argument(
        "--tts",
        type=str,
        default="noop",
        help="internal worker tts mode (default noop for TalkAlive PCM v1)",
    )
    parser.add_argument("--REF_FILE", type=str, default="")
    parser.add_argument("--REF_TEXT", type=str, default=None)

    parser.add_argument(
        "--transport",
        type=str,
        default="webrtc",
        help="output transport: webrtc/rtcpush",
    )
    parser.add_argument(
        "--stun",
        type=str,
        default="stun:stun.miwifi.com:3478,stun:stun.qq.com:3478,stun:stun.freeswitch.org:3478",
        help="Comma-separated STUN server URL(s) (empty to disable; TURN via TURN_URLS/ICE_SERVERS_JSON)",
    )
    parser.add_argument(
        "--push_url",
        type=str,
        default="http://localhost:1985/rtc/v1/whip/?app=live&stream=livestream",
    )
    parser.add_argument("--max_session", type=int, default=5)
    parser.add_argument(
        "--listenhost",
        type=str,
        default=os.environ.get("LISTEN_HOST", "127.0.0.1"),
        help="HTTP/WS listen host (default 127.0.0.1; override via LISTEN_HOST or --listenhost 0.0.0.0)",
    )
    parser.add_argument("--listenport", type=int, default=8010, help="HTTP/WS listen port")

    if _has_yaml:
        tmp_opt, _ = parser.parse_known_args(argv)
        config_path = tmp_opt.config
        if config_path and os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as fh:
                yaml_cfg = yaml.safe_load(fh)
            if yaml_cfg and isinstance(yaml_cfg, dict):
                parser.set_defaults(**_yaml_to_args(yaml_cfg))

    opt = parser.parse_args(argv)
    opt.customopt = []
    if opt.customvideo_config:
        with open(opt.customvideo_config, "r", encoding="utf-8") as fh:
            opt.customopt = json.load(fh)
    return opt
