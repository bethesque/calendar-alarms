#!/bin/bash

client_script_dir="$(cd -P "$(dirname "$0")" && pwd)"

cd $client_script_dir/../..

script/deploy/audio_clients.sh --tags codebase --skip-tags slow
