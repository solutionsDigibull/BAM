ARG KEYCLOAK_IMAGE=quay.io/keycloak/keycloak@sha256:b0f60d489d51c5d113390bdf5461d4c06e6051be026c05549f2e1e10ec352bcc
ARG JAVA_BUILD_IMAGE=jenkins/jenkins@sha256:161ec15b027ea80911256552191034bf2aaede1aa39dd06ca1fef60d9b585be5
FROM ${KEYCLOAK_IMAGE} AS keycloak-libraries

FROM ${JAVA_BUILD_IMAGE} AS provider-build
USER root
WORKDIR /provider
COPY --from=keycloak-libraries /opt/keycloak/lib/lib/main/ /keycloak-libraries/
COPY src/ src/
COPY resources/ resources/
COPY tests/ tests/
RUN mkdir -p classes && \
    javac --release 21 -cp '/keycloak-libraries/*' -d classes src/bullm/*.java && \
    javac --release 21 -cp '/keycloak-libraries/*:classes' -d test-classes tests/bullm/*.java && \
    java -cp '/keycloak-libraries/*:classes:test-classes' bullm.EmailOtpTest && \
    jar --create --file bullm-email-otp.jar -C classes . -C resources .

FROM ${KEYCLOAK_IMAGE}
COPY --from=provider-build --chown=1000:0 /provider/bullm-email-otp.jar /opt/keycloak/providers/bullm-email-otp.jar
RUN /opt/keycloak/bin/kc.sh build --db=postgres
