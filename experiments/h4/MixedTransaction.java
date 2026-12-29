package healthcare;

import ca.uhn.fhir.rest.annotation.Transaction;
import ca.uhn.fhir.rest.annotation.TransactionParam;
import ca.uhn.fhir.rest.api.RestOperationTypeEnum;
import ca.uhn.fhir.rest.api.server.RequestDetails;
import ca.uhn.fhir.rest.server.exceptions.ResourceGoneException;
import ca.uhn.fhir.rest.server.exceptions.ResourceNotFoundException;
import ca.uhn.fhir.rest.server.method.BaseResourceReturningMethodBinding;
import ca.uhn.fhir.rest.server.servlet.ServletRequestDetails;
import ca.uhn.fhir.rest.server.util.ServletRequestUtil;
import com.google.common.collect.ArrayListMultimap;
import org.hl7.fhir.r4.model.Bundle;
import org.hl7.fhir.r4.model.Resource;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import static healthcare.Authorization.json;
import static healthcare.Probe.failure;
import static org.hl7.fhir.r4.model.Bundle.HTTPVerb.GET;

@Component
public class MixedTransaction {
    private final ObjectProvider<Storage> storage;
    private final ObjectProvider<PlatformTransactionManager> transactions;

    MixedTransaction(ObjectProvider<Storage> storage, ObjectProvider<PlatformTransactionManager> transactions) {
        this.storage = storage;
        this.transactions = transactions;
    }

    @Transaction
    public Bundle transaction(RequestDetails request, @TransactionParam Bundle bundle) {
        var probe = Probe.of(request);
        probe.bundle = true;
        probe.require("bundle", json.createObjectNode().put("bundleType", bundle.getType().toCode()));
        var pending = json.createArrayNode();
        var writes = new Bundle().setType(Bundle.BundleType.TRANSACTION);
        for (var entry : bundle.getEntry()) {
            var op = entry.getRequest();
            String url = op.getUrl();
            if (op.hasIfNoneExist() || op.hasIfNoneMatch() || op.hasIfModifiedSince()) {
                throw failure(400);
            }
            boolean instance = url.matches("[A-Z][A-Za-z0-9]*/[a-zA-Z0-9.-]+");
            switch (op.getMethod()) {
                case GET, PUT, PATCH -> {
                    if (!instance) {
                        throw failure(403);
                    }
                }
                case POST -> {
                    if (!url.matches("[A-Z][A-Za-z0-9]*")) {
                        throw failure(403);
                    }
                }
                default -> throw failure(403);
            }
            if (op.getMethod() != GET) {
                pending.addObject().put("type", url.split("/")[0]).put("method", op.getMethod().toCode());
                writes.addEntry(entry);
                if (op.hasIfMatch()) {
                    probe.matches.put(url, op.getIfMatch());
                }
            }
        }
        var dao = storage.getObject().daos.<Bundle, Object>getSystemDao();
        if (bundle.getType() == Bundle.BundleType.BATCH) {
            return dao.transaction(request, bundle);
        }
        if (bundle.getType() != Bundle.BundleType.TRANSACTION || !writes.hasEntry()) {
            throw failure(403);
        }
        probe.auth.pendingTypes = pending;
        if (writes.getEntry().size() == bundle.getEntry().size()) {
            return dao.transaction(request, bundle);
        }

        // HAPI's ordinary transaction processes GETs after the write transaction.
        return new TransactionTemplate(transactions.getObject()).execute(status -> {
            probe.mark("outer");
            probe.watch();
            var written = dao.transactionNested(request, writes).getEntry().iterator();
            var result = new Bundle().setType(Bundle.BundleType.TRANSACTIONRESPONSE);
            for (var entry : bundle.getEntry()) {
                if (entry.getRequest().getMethod() == GET) {
                    var read = read((ServletRequestDetails) request, entry.getRequest().getUrl());
                    result.addEntry().setResource(read).getResponse().setStatus("200 OK");
                } else {
                    result.addEntry(written.next());
                }
            }
            return result;
        });
    }

    private Resource read(ServletRequestDetails request, String url) {
        var sub = ServletRequestUtil.getServletSubRequestDetails(request, url, "GET", ArrayListMultimap.create());
        var server = request.getServer();
        var method = server.determineResourceMethod(sub, sub.getRequestPath());
        if (!(method instanceof BaseResourceReturningMethodBinding binding)
                || binding.getRestOperationType(sub) != RestOperationTypeEnum.READ) {
            throw failure(403);
        }
        sub.setRestOperationType(binding.getRestOperationType(sub));
        Probe.of(sub).mark("explicit");
        try {
            return (Resource) binding.doInvokeServer(server, sub);
        } catch (ResourceNotFoundException | ResourceGoneException e) {
            throw failure(403);
        }
    }
}
