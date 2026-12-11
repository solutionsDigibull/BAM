phase tools setup_tools; phase clone clone; cd repo
phase uvsync bash -c 'cd server && uv sync --locked'
phase envfile bash -c 'while IFS= read -r line; do case "$line" in *=change-me-*) echo "${line%%=*}=$(openssl rand -hex 32)" ;; *) echo "$line" ;; esac; done < compose/.env.example > compose/.env.ci; chmod -R a+rwX client'
phase make_up make up ENV_FILE=compose/.env.ci
emit "CONTAINERS $(docker ps -q | wc -l) docker_mem_mb=$(docker stats --no-stream --format '{{.MemUsage}}' | awk '{v=$1; if (v ~ /GiB/) {sub(/GiB/,"",v); s+=v*1024} else if (v ~ /MiB/) {sub(/MiB/,"",v); s+=v}} END{printf "%d", s}')"
