# Real Captures (`tests/fixtures/real/`)

- **Captured (UTC):** 2026-12-08 17:50 UTC
- **Java:** java version "25.0.1" 2025-10-21 LTS
- **JaCoCo:** `org.jacoco:jacoco-maven-plugin:0.8.16`
- **PIT:** `org.pitest:pitest-maven:1.30.2` + `org.pitest:pitest-junit5-plugin:1.2.3`
- **Descartes:** `eu.stamp-project:descartes:1.3.4`

## Files
- `pricing-jacoco.xml`, `pricing-jacoco.log`, `surefire/*`: `-B --no-transfer-progress -Dstyle.color=never org.jacoco:jacoco-maven-plugin:0.8.16:prepare-agent test org.jacoco:jacoco-maven-plugin:0.8.16:report`
- `pricing-mutations-defaults-matrix.xml`, `pricing-pit-defaults-matrix.log`: `-B --no-transfer-progress -Dstyle.color=never test-compile org.pitest:pitest-maven:1.30.2:mutationCoverage -DtargetClasses=com.acme.pricing.* -Dmutators=DEFAULTS -DoutputFormats=XML,HTML -DtimestampedReports=false -DfullMutationMatrix=true -Dthreads=4`
- `pricing-mutations-stronger-matrix.xml`, `pricing-pit-stronger-matrix.log`: `-B --no-transfer-progress -Dstyle.color=never test-compile org.pitest:pitest-maven:1.30.2:mutationCoverage -DtargetClasses=com.acme.pricing.* -Dmutators=STRONGER -DoutputFormats=XML,HTML -DtimestampedReports=false -DfullMutationMatrix=true -Dthreads=4`
- `pricing-mutations-nomatrix.xml`, `pricing-pit-nomatrix.log`: `-B --no-transfer-progress -Dstyle.color=never test-compile org.pitest:pitest-maven:1.30.2:mutationCoverage -DtargetClasses=com.acme.pricing.* -Dmutators=DEFAULTS -DoutputFormats=XML -DtimestampedReports=false -DfullMutationMatrix=false -Dthreads=4`
- `pricing-descartes-mutations.xml`, `pricing-descartes-methods.json`, `pricing-descartes.log`: `-B --no-transfer-progress -Dstyle.color=never test-compile org.pitest:pitest-maven:1.30.2:mutationCoverage -DtargetClasses=com.acme.pricing.* -DoutputFormats=XML,METHODS -DtimestampedReports=false -DfullMutationMatrix=true -Dthreads=4`
- `mvn-failing-test.log`, `surefire/failing-TEST-com.acme.pricing.BrokenTest.xml`: `mvn -B test -pl pricing` with deliberate assertion failure
- `pit-failing-test.log`: PIT run aborted on red test suite (`BrokenTest`)
