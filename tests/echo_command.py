#!/usr/bin/env python3
import json
import sys

payload = json.load(sys.stdin)
print("received: " + payload["arguments"])
