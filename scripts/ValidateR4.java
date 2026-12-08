import ca.uhn.fhir.context.FhirContext;
import ca.uhn.fhir.context.support.DefaultProfileValidationSupport;
import ca.uhn.fhir.validation.FhirValidator;
import org.hl7.fhir.common.hapi.validation.support.CommonCodeSystemsTerminologyService;
import org.hl7.fhir.common.hapi.validation.support.InMemoryTerminologyServerValidationSupport;
import org.hl7.fhir.common.hapi.validation.support.ValidationSupportChain;
import org.hl7.fhir.common.hapi.validation.validator.FhirInstanceValidator;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.ArrayList;
import java.util.List;

/** Offline R4 instance validation including common MIME/status code systems. */
public class ValidateR4 {
    private static String sha256(byte[] content) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(content));
    }

    private static String validatorDigest() throws Exception {
        Path jar = Path.of(FhirContext.class.getProtectionDomain().getCodeSource().getLocation().toURI());
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (var in = Files.newInputStream(jar)) {
            byte[] buffer = new byte[65536];
            int size;
            while ((size = in.read(buffer)) != -1) digest.update(buffer, 0, size);
        }
        return HexFormat.of().formatHex(digest.digest());
    }

    public static void main(String[] args) throws Exception {
        FhirContext ctx = FhirContext.forR4();
        var support = new ValidationSupportChain(
            new DefaultProfileValidationSupport(ctx),
            new CommonCodeSystemsTerminologyService(ctx),
            new InMemoryTerminologyServerValidationSupport(ctx));
        FhirValidator validator = ctx.newValidator();
        validator.registerValidatorModule(new FhirInstanceValidator(support));
        boolean batch = args.length == 2 && args[0].equals("--batch");
        List<Path> inputs = new ArrayList<>();
        if (batch) {
            try (var paths = Files.list(Path.of(args[1]))) {
                paths.filter(p -> p.getFileName().toString().matches("case-[0-9]+"))
                    .sorted().forEach(p -> inputs.add(p.resolve("bundle.json")));
            }
            if (inputs.isEmpty()) throw new IllegalArgumentException("Empty collection");
        } else {
            if (args.length != 2) throw new IllegalArgumentException("Use INPUT OUTPUT or --batch DIRECTORY");
            inputs.add(Path.of(args[0]));
        }
        String validatorHash = validatorDigest();
        boolean successful = true;
        for (Path input : inputs) {
            Path output = batch ? input.getParent().resolve("validation/outcome.json") : Path.of(args[1]);
            if (Files.exists(output)) throw new IllegalArgumentException("Validation output already exists");
            if (output.getParent() != null) Files.createDirectories(output.getParent());
            byte[] bundle = Files.readAllBytes(input);
            var result = validator.validateWithResult(new String(bundle, StandardCharsets.UTF_8));
            byte[] outcome = ctx.newJsonParser().setPrettyPrint(true)
                .encodeResourceToString(result.toOperationOutcome()).getBytes(StandardCharsets.UTF_8);
            String name = output.getFileName().toString().replaceFirst("[.]json$", "");
            Path receipt = output.resolveSibling(name + ".receipt.json");
            String evidence = """
                {
                  "version": "base-r4/1",
                  "bundle_sha256": "%s",
                  "outcome_sha256": "%s",
                  "validator_sha256": "%s",
                  "successful": %b
                }
                """.formatted(sha256(bundle), sha256(outcome), validatorHash, result.isSuccessful());
            // Publish the outcome last so an interrupted write never looks like a legacy run.
            Files.writeString(receipt, evidence, StandardOpenOption.CREATE_NEW);
            Files.write(output, outcome, StandardOpenOption.CREATE_NEW);
            successful &= result.isSuccessful();
            System.out.println(input.getParent().getFileName() + ": successful=" + result.isSuccessful()
                + "; messages=" + result.getMessages().size());
        }
        if (!successful) System.exit(1);
    }
}
