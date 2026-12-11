phase clone clone; cd repo
phase build docker buildx build --load -t sbam-worker:bench -f compose/docker/server.Dockerfile --target prod --build-arg PACKAGE=sbam-workers --build-arg ROLE=worker .
emit "IMAGE_MB $(docker image inspect sbam-worker:bench --format '{{.Size}}' | awk '{printf "%d", $1/1048576}')"
phase scan docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy:0.74.0@sha256:62b1e65e8869bc4b4c6aa4fa2b21595256c7c2f6018a9d9ad61caf87187c1969 image --scanners vuln --format json --output /dev/null sbam-worker:bench
