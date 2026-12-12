phase clone clone; cd repo
phase build docker buildx build --load -t sbam-web:bench -f compose/docker/web.Dockerfile --target prod .
emit "IMAGE_MB $(docker image inspect sbam-web:bench --format '{{.Size}}' | awk '{printf "%d", $1/1048576}')"
