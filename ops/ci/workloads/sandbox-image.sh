phase clone clone; cd repo
phase build bash -c 'docker build -q -f compose/docker/skill-runtime.Dockerfile -t skill-runtime:local . && docker build -q -f compose/docker/sandbox-runner.Dockerfile --build-arg RUNTIME_IMAGE=skill-runtime:local -t sbam-sandbox-runner:ci .'
T=aquasec/trivy:0.74.0@sha256:62b1e65e8869bc4b4c6aa4fa2b21595256c7c2f6018a9d9ad61caf87187c1969
phase scan bash -c "mkdir -p reports; docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v \$PWD/reports:/reports $T image --scanners vuln --format json --output /reports/t.json sbam-sandbox-runner:ci && docker run --rm -v /var/run/docker.sock:/var/run/docker.sock $T image --scanners vuln --severity CRITICAL --ignore-unfixed --exit-code 1 sbam-sandbox-runner:ci"
