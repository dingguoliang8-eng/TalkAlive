###############################################################################
#  Copyright (C) 2024 LiveTalking@lipku (https://github.com/lipku/LiveTalking)
#  Modified by TalkAlive Contributors (2026):
#    - Default to stdout StreamHandler (opt-in file log via LIVETALKING_LOG_FILE)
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

import logging
import os

logger = logging.getLogger("talkalive.livetalking")
logger.setLevel(logging.INFO)

if not logger.handlers:
    _formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    _stream_handler = logging.StreamHandler()
    _stream_handler.setFormatter(_formatter)
    _stream_handler.setLevel(logging.INFO)
    logger.addHandler(_stream_handler)

    _log_file = os.environ.get("LIVETALKING_LOG_FILE", "").strip()
    if _log_file:
        _file_handler = logging.FileHandler(_log_file, encoding="utf-8")
        _file_handler.setFormatter(_formatter)
        _file_handler.setLevel(logging.INFO)
        logger.addHandler(_file_handler)
