import ca.uhn.fhir.context.FhirContext;
import ca.uhn.fhir.context.support.DefaultProfileValidationSupport;
import ca.uhn.fhir.validation.ValidationOptions;
import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import org.hl7.fhir.common.hapi.validation.support.CommonCodeSystemsTerminologyService;
import org.hl7.fhir.common.hapi.validation.support.InMemoryTerminologyServerValidationSupport;
import org.hl7.fhir.common.hapi.validation.support.PrePopulatedValidationSupport;
import org.hl7.fhir.common.hapi.validation.support.ValidationSupportChain;
import org.hl7.fhir.common.hapi.validation.validator.FhirInstanceValidator;
import org.hl7.fhir.r4.model.StructureDefinition;

/** Validate single resources against explicit AU Core profiles using local definitions only. */
public class ValidateAuCore {
    private static final String BASE = "http://hl7.org.au/fhir/core/StructureDefinition/au-core-";

    public static void main(String[] args) throws Exception {
        Path work = Path.of(args[0]);
        var context = FhirContext.forR4();
        var parser = context.newJsonParser();
        var packages = new PrePopulatedValidationSupport(context);
        try (var definitions = Files.newBufferedReader(work.resolve("definitions.jsonl"))) {
            String line;
            while ((line = definitions.readLine()) != null) {
                packages.addResource(parser.parseResource(line));
            }
        }
        var support = new ValidationSupportChain(
            packages, new DefaultProfileValidationSupport(context),
            new CommonCodeSystemsTerminologyService(context),
            new InMemoryTerminologyServerValidationSupport(context));
        var validator = context.newValidator();
        validator.registerValidatorModule(new FhirInstanceValidator(support));

        try (var jobs = Files.newBufferedReader(work.resolve("jobs.jsonl"));
             var output = Files.newBufferedWriter(work.resolve("outcomes.jsonl"), StandardOpenOption.CREATE_NEW)) {
            String line;
            String previous = "";
            JsonArray entries = null;
            while ((line = jobs.readLine()) != null) {
                var job = JsonParser.parseString(line).getAsJsonObject();
                String digest = job.get("bundle_sha256").getAsString();
                if (!digest.equals(previous)) {
                    String bundle = Files.readString(work.resolve(digest + ".json"));
                    entries = JsonParser.parseString(bundle).getAsJsonObject().getAsJsonArray("entry");
                    previous = digest;
                }
                var entry = entries.get(job.get("index").getAsInt()).getAsJsonObject();
                var resource = entry.getAsJsonObject("resource");
                String url = job.get("profile").getAsString();
                if (!url.startsWith(BASE)
                        || !(packages.fetchStructureDefinition(url) instanceof StructureDefinition profile)
                        || !"2.0.0".equals(profile.getVersion()) || !profile.hasSnapshot()
                        || !profile.getType().equals(resource.get("resourceType").getAsString())) {
                    throw new IllegalArgumentException("Missing or mismatched AU Core 2.0.0 profile " + url);
                }
                var result = validator.validateWithResult(resource.toString(), new ValidationOptions().addProfile(url));
                var issues = new JsonArray();
                for (var message : result.getMessages()) {
                    var issue = new JsonObject();
                    issue.addProperty("severity", message.getSeverity().name());
                    issue.addProperty("code", message.getMessageId());
                    issue.addProperty("path", message.getLocationString());
                    issue.addProperty("detail", message.getMessage());
                    issues.add(issue);
                }
                job.addProperty("errors", !result.isSuccessful());
                job.add("issues", issues);
                output.write(job.toString());
                output.newLine();
            }
        }
    }
}
