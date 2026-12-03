import ca.uhn.fhir.context.FhirContext;
import ca.uhn.fhir.context.support.DefaultProfileValidationSupport;
import ca.uhn.fhir.validation.FhirValidator;
import org.hl7.fhir.common.hapi.validation.support.CommonCodeSystemsTerminologyService;
import org.hl7.fhir.common.hapi.validation.support.InMemoryTerminologyServerValidationSupport;
import org.hl7.fhir.common.hapi.validation.support.ValidationSupportChain;
import org.hl7.fhir.common.hapi.validation.validator.FhirInstanceValidator;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;

/** Offline R4 instance validation including common MIME/status code systems. */
public class ValidateR4 {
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
        boolean successful = true;
        for (Path input : inputs) {
            Path output = batch ? input.getParent().resolve("validation/outcome.json") : Path.of(args[1]);
            if (Files.exists(output)) throw new IllegalArgumentException("Validation output already exists");
            if (output.getParent() != null) Files.createDirectories(output.getParent());
            var result = validator.validateWithResult(Files.readString(input));
            Files.writeString(output, ctx.newJsonParser().setPrettyPrint(true)
                .encodeResourceToString(result.toOperationOutcome()));
            successful &= result.isSuccessful();
            System.out.println(input.getParent().getFileName() + ": successful=" + result.isSuccessful()
                + "; messages=" + result.getMessages().size());
        }
        if (!successful) System.exit(1);
    }
}
