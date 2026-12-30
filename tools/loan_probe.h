/* Shared native loan observer for the external C probe and MIR audit mode.
   No retains, releases or heap traversal. Scan only inline managed fields. */
#ifndef SIRIUS_ARC_AUDIT
#error loan probe requires SIRIUS_ARC_AUDIT
#endif
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

typedef struct { uintptr_t address; uint64_t identity; } LoanRef;
typedef struct LoanProbe {
    const void *value, *source;
    S_ArcAuditScan scan;
    struct LoanProbe *parent;
    uint64_t epoch, parent_epoch, source_epoch;
    const uint64_t *owner_epoch;
    const uint64_t *value_epoch, *lifetime_epoch, *source_lifetime_epoch;
    uint64_t value_generation, lifetime_generation, source_lifetime_generation;
    size_t count, capacity;
    LoanRef *extra;
    LoanRef small[4];
} LoanProbe;
typedef struct { LoanProbe *loan; size_t index; bool capture; } LoanVisit;
#ifdef SIRIUS_SPLIT_LOAN_STATE
extern const char *s_split_loan_site;
#define loan_site s_split_loan_site
#else
static const char *loan_site;
#endif
static inline void loan_at(const char *site) { loan_site = site; }
static _Noreturn void loan_fail(const char *reason) {
    fprintf(stderr, "Sirius loan audit: %s (%s)\n", reason, loan_site ? loan_site : "probe");
    fflush(stderr);
    _Exit(87);
}
static inline void loan_visit(const void *object, void *opaque) {
    LoanVisit *visit = opaque;
    LoanProbe *loan = visit->loan;
    size_t index = visit->index++;
    uint64_t identity = s_arc_audit_identity(object);
    if (object && !identity) loan_fail("unregistered borrowed reference");
    if (visit->capture) {
        if (index >= 4 && index - 4 >= loan->capacity) {
            if (loan->capacity > SIZE_MAX / 2 / sizeof(LoanRef)) loan_fail("snapshot overflow");
            size_t capacity = loan->capacity ? loan->capacity * 2 : 4;
            LoanRef *next = realloc(loan->extra, capacity * sizeof(*next));
            if (!next) loan_fail("out of memory");
            loan->extra = next;
            loan->capacity = capacity;
        }
        LoanRef *ref = index < 4 ? &loan->small[index] : &loan->extra[index - 4];
        *ref = (LoanRef){(uintptr_t)object, identity};
    } else {
        if (index >= loan->count) loan_fail("borrowed reference shape changed");
        LoanRef ref = index < 4 ? loan->small[index] : loan->extra[index - 4];
        if (ref.address != (uintptr_t)object || ref.identity != identity)
            loan_fail("borrowed reference provenance changed");
    }
}
static inline void loan_scan(LoanProbe *loan, const void *cell, bool capture) {
    LoanVisit visit = {loan, 0, capture};
    if (loan->scan) loan->scan(cell, loan_visit, &visit);
    if (capture) loan->count = visit.index;
    else if (visit.index != loan->count) loan_fail("borrowed reference shape changed");
}
static inline void loan_write(uint64_t *epoch) {
    if (*epoch == UINT64_MAX) loan_fail("owner epoch overflow");
    ++*epoch;
}
static inline void loan_check(LoanProbe *loan) {
    if (!loan->epoch) loan_fail("borrowed cell used before definition");
    if (loan->value_epoch && *loan->value_epoch != loan->value_generation)
        loan_fail("borrowed physical cell reused");
    if (loan->lifetime_epoch && *loan->lifetime_epoch != loan->lifetime_generation)
        loan_fail("borrowed logical lifetime ended");
    if (loan->source_lifetime_epoch && *loan->source_lifetime_epoch != loan->source_lifetime_generation)
        loan_fail("source logical lifetime ended");
    if (loan->parent) {
        if (loan->parent->epoch != loan->parent_epoch) loan_fail("borrowed source cell reused");
        loan_check(loan->parent);
    }
    if (loan->owner_epoch && *loan->owner_epoch != loan->source_epoch)
        loan_fail("owning source cell overwritten or consumed");
    loan_scan(loan, loan->source, false);
    loan_scan(loan, loan->value, false);
}
static inline void loan_capture(LoanProbe *loan, const void *value, const void *source,
                         S_ArcAuditScan scan, LoanProbe *parent, const uint64_t *owner_epoch) {
    if (parent) loan_check(parent);
    if (parent == loan || loan->epoch == UINT64_MAX) loan_fail("invalid loan definition");
    ++loan->epoch;
    loan->parent = parent;
    loan->parent_epoch = parent ? parent->epoch : 0;
    loan->owner_epoch = owner_epoch;
    loan->source_epoch = owner_epoch ? *owner_epoch : 0;
    loan->value_epoch = loan->lifetime_epoch = loan->source_lifetime_epoch = NULL;
    loan->value = value;
    loan->source = source;
    loan->scan = scan;
    loan_scan(loan, source, true);
    loan_scan(loan, value, false);
}
static inline void loan_finish(LoanProbe *loan) { free(loan->extra); }

/* Logical lifetime generations are deliberately separate from physical cell
   generations. A scope exit of an old occupant must not invalidate a new one. */
static inline void loan_capture_logical(LoanProbe *loan, const void *value,
        const void *source, S_ArcAuditScan scan, LoanProbe *parent,
        const uint64_t *owner_epoch, const uint64_t *value_epoch,
        const uint64_t *lifetime_epoch, const uint64_t *source_lifetime_epoch) {
    loan_capture(loan, value, source, scan, parent, owner_epoch);
    loan->value_epoch = value_epoch;
    loan->value_generation = value_epoch ? *value_epoch : 0;
    loan->lifetime_epoch = lifetime_epoch;
    loan->lifetime_generation = lifetime_epoch ? *lifetime_epoch : 0;
    loan->source_lifetime_epoch = source_lifetime_epoch;
    loan->source_lifetime_generation = source_lifetime_epoch ? *source_lifetime_epoch : 0;
}

/* A direct call supplies one token per borrowed parameter, in parameter
   order. The callee consumes the pending frame before it can call recursively.
   Tokens live in the caller's C frame until it returns from the call. */
typedef struct { uint64_t target; size_t count; LoanProbe *tokens; } LoanCall;
#ifdef SIRIUS_SPLIT_LOAN_STATE
extern LoanCall *s_split_loan_pending;
#define loan_pending s_split_loan_pending
#else
static LoanCall *loan_pending;
#endif
static inline void loan_call_begin(LoanCall *frame) {
    if (loan_pending) loan_fail("unconsumed caller loan frame");
    loan_pending = frame;
}
static inline LoanCall *loan_call_accept(uint64_t target, size_t count) {
    LoanCall *frame = loan_pending;
    if (!frame || frame->target != target || frame->count != count)
        loan_fail("missing or mismatched caller loan frame");
    loan_pending = NULL;
    return frame;
}
static inline void loan_call_parameter(LoanProbe *loan, LoanProbe *token,
        const void *value, const void *parameter, S_ArcAuditScan scan,
        const uint64_t *value_epoch, const uint64_t *lifetime_epoch) {
    loan_check(token);
    loan_scan(token, parameter, false);
    loan_capture_logical(loan, value, parameter, scan, token, NULL,
                         value_epoch, lifetime_epoch, NULL);
}
static inline void loan_call_end(LoanCall *frame) {
    if (loan_pending) loan_fail("caller loan frame not accepted");
    for (size_t i = 0; i < frame->count; ++i) {
        loan_check(&frame->tokens[i]);
        loan_finish(&frame->tokens[i]);
    }
}

/* Check the actually executed label against the preceding MIR instruction's
   successors, so edge-specific lexical invalidation cannot silently miss a
   jump to a different label. */
typedef struct { int64_t previous, next, other; } LoanFlow;
static inline int64_t loan_flow_step(LoanFlow *flow, int64_t pc, int64_t next, int64_t other) {
    if (pc != flow->next && pc != flow->other) loan_fail("unexpected control-flow edge");
    int64_t previous = flow->previous;
    *flow = (LoanFlow){pc, next, other};
    return previous;
}
