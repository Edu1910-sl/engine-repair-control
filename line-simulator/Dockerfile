# Simulador de linha (Java 21). Build em duas etapas: Maven compila e testa, a imagem final só leva o JRE.
FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -q -B dependency:go-offline
COPY src ./src
RUN mvn -q -B package

FROM eclipse-temurin:21-jre
WORKDIR /app
RUN useradd --system --uid 10001 simulator
COPY --from=build /src/target/line-simulator.jar /app/line-simulator.jar
USER simulator
ENV ERC_BASE_URL=http://web:8000 \
    SIM_INTERVAL_SECONDS=5 \
    SIM_DEVIATION_RATE=0.08
ENTRYPOINT ["java", "-jar", "/app/line-simulator.jar"]
