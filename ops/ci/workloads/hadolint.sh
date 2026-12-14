phase clone clone; cd repo
phase hadolint bash -c 'rc=0; for f in compose/docker/*.Dockerfile; do docker run --rm -i hadolint/hadolint:v2.14.0@sha256:27086352fd5e1907ea2b934eb1023f217c5ae087992eb59fde121dce9c9ff21e < "$f" || rc=1; done; exit $rc'
