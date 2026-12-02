ARG KEYCLOAK_IMAGE=quay.io/keycloak/keycloak@sha256:b0f60d489d51c5d113390bdf5461d4c06e6051be026c05549f2e1e10ec352bcc
ARG JAVA_BUILD_IMAGE=eclipse-temurin:21-jdk-jammy@sha256:d8f38a1b0dd10ea48bfdd161614157d29ef6154ca86371446dcd54cadcda8faf
FROM ${KEYCLOAK_IMAGE} AS keycloak-libraries

FROM ${JAVA_BUILD_IMAGE} AS provider-build
WORKDIR /provider
RUN chown 1000:1000 /provider
USER 1000:1000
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
