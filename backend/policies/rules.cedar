// Phir Milenge policies. Default is DENY: anything not permitted below is refused.
// forbid always beats permit, so the forbid rules are the hard safety invariants.

// ---------------------------------------------------------------- clusters

// Desk volunteers open preventive or reactive clusters at their own desk only.
@id("create-cluster-own-desk")
permit (principal, action == Action::"CreateCluster", resource)
when { principal.role == "desk" && resource == principal.desk };

// Desk isolation: a desk reads only the clusters it owns.
@id("read-cluster-own-desk")
permit (principal, action == Action::"ReadCluster", resource)
when { resource.desk == principal.desk };

// Scoped context: while a volunteer holds a live candidate pair at their desk,
// they may see the family that pair belongs to (even if another desk owns it),
// to confirm "is this Dadu from CLUSTER-905?". Every use is written to the audit chain.
@id("view-cluster-context-with-active-pair")
permit (principal, action == Action::"ViewClusterContext", resource)
when {
  principal.role == "desk" &&
  context has active_pair &&
  context.active_pair.desk == principal.desk &&
  context.active_pair.status == "pending_review" &&
  (context.active_pair.missing_node in resource ||
   context.active_pair.found_node in resource)
};

// ---------------------------------------------------------------- QR bands

// Any signed-in field or desk volunteer may resolve an opaque QR-<uuid> band.
// Unauthenticated callers never reach Cedar (API Gateway JWT authorizer), and
// a principal without one of these roles is denied.
@id("scan-qr-volunteers")
permit (principal, action == Action::"ScanQr", resource)
when { ["field", "desk"].contains(principal.role) };

// ---------------------------------------------------------------- faces

// Zero browsing: nobody, not even admin, can list or page through faces.
@id("forbid-browse-faces")
forbid (principal, action == Action::"BrowseFaces", resource);

@id("index-face-volunteers")
permit (principal, action == Action::"IndexFace", resource)
when { ["field", "desk"].contains(principal.role) };

// Consent gate: a face is never indexed without recorded spoken consent.
@id("forbid-index-without-consent")
forbid (principal, action == Action::"IndexFace", resource)
unless { resource.consent_recorded };

// ---------------------------------------------------------------- candidate pairs

@id("view-pair-own-desk")
permit (principal, action in [Action::"ViewCandidatePair", Action::"RejectPair"], resource)
when { principal.role == "desk" && resource.desk == principal.desk };

@id("approve-pair-own-desk")
permit (principal, action == Action::"ApprovePair", resource)
when {
  principal.role == "desk" &&
  resource.desk == principal.desk &&
  resource.status == "pending_review"
};

// One volunteer cannot count as two approvals.
@id("forbid-double-approval")
forbid (principal, action == Action::"ApprovePair", resource)
when { resource has first_approver && resource.first_approver == principal };

@id("start-handover-after-approval")
permit (principal, action == Action::"StartHandover", resource)
when {
  principal.role == "desk" &&
  resource.desk == principal.desk &&
  resource.status == "pending_review" &&
  resource has first_approver
};

// Minors (either side of the pair under 18, or age unknown = 0) need two
// distinct volunteers before any handover starts.
@id("forbid-minor-handover-without-two-approvals")
forbid (principal, action == Action::"StartHandover", resource)
when {
  (resource.missing_node.age < 18 || resource.found_node.age < 18) &&
  !(resource has first_approver &&
    resource has second_approver &&
    resource.first_approver != resource.second_approver)
};

@id("confirm-handover-own-desk")
permit (principal, action == Action::"ConfirmHandover", resource)
when {
  principal.role == "desk" &&
  resource.desk == principal.desk &&
  resource.status == "handover_pending"
};

// ---------------------------------------------------------------- audit

@id("view-audit")
permit (principal, action == Action::"ViewAudit", resource)
when { ["desk", "admin"].contains(principal.role) };

// ---------------------------------------------------------------- control room

@id("read-control-room-admin")
permit (principal, action == Action::"ReadControlRoom", resource)
when { principal.role == "admin" };
