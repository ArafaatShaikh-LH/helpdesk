<template>
  <div class="flex h-full min-h-0 flex-col bg-surface-white text-ink-gray-9">
    <header class="border-b border-outline-gray-1 px-6 py-4 text-sm">
      {{ __("Helpdesk") }} / {{ __("Spam review") }}
    </header>
    <div v-if="!auth.canReviewSpam" role="alert" class="p-8">
      {{ __("Spam review is restricted to authorised reviewers.") }}
    </div>
    <div v-else class="overflow-auto p-6">
      <h1 class="text-2xl font-semibold">{{ __("Spam review") }}</h1>
      <p class="mt-2 text-sm text-ink-gray-6">
        {{
          __(
            "Check emails caught by Gmail before they enter ticket automation."
          )
        }}
      </p>
      <div
        class="my-5 rounded-lg border border-outline-gray-2 bg-surface-gray-1 p-4 text-sm"
      >
        <strong>{{ __("Waiting here uses no AI tokens.") }}</strong>
        {{
          __(
            "Release genuine emails for normal processing. Discard junk without creating a ticket."
          )
        }}
      </div>
      <div class="flex flex-wrap gap-2" aria-label="Review status">
        <Button
          v-for="value in statuses"
          :key="value"
          :variant="status === value ? 'solid' : 'subtle'"
          @click="changeStatus(value)"
          >{{ __(value) }}</Button
        >
      </div>
      <form
        class="my-5 flex flex-wrap items-end gap-3"
        @submit.prevent="
          start = 0;
          load();
        "
      >
        <label class="text-sm"
          >{{ __("Search subject or sender")
          }}<input
            v-model="search"
            type="search"
            class="mt-1 block rounded border-outline-gray-2"
        /></label>
        <label class="text-sm"
          >{{ __("Mailbox name")
          }}<input
            v-model="mailbox"
            class="mt-1 block rounded border-outline-gray-2"
            :placeholder="__('All mailboxes')"
        /></label>
        <Button type="submit" :loading="list.loading">{{
          __("Search")
        }}</Button>
        <Button :loading="list.loading" @click="load">{{
          __("Refresh")
        }}</Button>
      </form>
      <p
        v-if="error"
        role="alert"
        class="mb-4 rounded border border-outline-gray-3 p-3 text-sm"
      >
        {{ error }}
      </p>
      <p v-if="list.loading" role="status" class="py-8">
        {{ __("Loading emails…") }}
      </p>
      <div
        v-else
        class="overflow-x-auto rounded-lg border border-outline-gray-2"
      >
        <table class="w-full min-w-[700px] text-left text-sm">
          <thead class="bg-surface-gray-1 text-ink-gray-6">
            <tr>
              <th class="p-3">{{ __("Email") }}</th>
              <th class="p-3">{{ __("Mailbox") }}</th>
              <th class="p-3">{{ __("Original email date (UTC)") }}</th>
              <th class="p-3">{{ __("Imported") }}</th>
              <th class="p-3">{{ __("Status") }}</th>
              <th class="p-3"></th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="email in list.data || []"
              :key="email.name"
              class="border-t border-outline-gray-1"
            >
              <td class="p-3">
                <button
                  class="text-left font-medium hover:underline"
                  :disabled="detail.loading"
                  @click="openEmail(email.name)"
                >
                  {{ email.subject }}
                </button>
                <div class="mt-1 text-xs text-ink-gray-5">
                  {{ email.sender }}
                </div>
              </td>
              <td class="p-3">{{ email.email_account }}</td>
              <td class="p-3">{{ formatDate(email.email_date) }}</td>
              <td class="p-3">{{ formatDate(email.imported_at) }}</td>
              <td class="p-3">{{ __(email.status) }}</td>
              <td class="p-3">
                <Button
                  :disabled="detail.loading"
                  @click="openEmail(email.name)"
                  >{{ __("Review") }}</Button
                >
              </td>
            </tr>
            <tr v-if="!list.data?.length">
              <td colspan="6" class="p-8 text-center text-ink-gray-5">
                {{ __("No emails in this view.") }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="mt-4 flex gap-3">
        <Button
          :disabled="start === 0 || list.loading"
          @click="
            start -= 50;
            load();
          "
          >{{ __("Previous") }}</Button
        ><Button
          :disabled="list.data?.length !== 50 || list.loading"
          @click="
            start += 50;
            load();
          "
          >{{ __("Next") }}</Button
        >
      </div>
      <p class="mt-6 text-xs text-ink-gray-5">
        {{
          __(
            "Original Gmail messages are kept. No replies are sent from this screen."
          )
        }}
      </p>
    </div>
    <dialog
      ref="dialog"
      class="m-auto max-h-[90vh] w-[700px] max-w-[94vw] overflow-auto rounded-xl border border-outline-gray-2 p-6 text-ink-gray-9 backdrop:bg-black/30"
      aria-labelledby="spam-email-title"
      @close="confirmation = ''"
    >
      <template v-if="detail.data">
        <div class="mb-4 flex items-start justify-between gap-4">
          <h2 id="spam-email-title" class="text-xl font-semibold">
            {{ detail.data.subject }}
          </h2>
          <Button :disabled="decision.loading" @click="dialog?.close()">{{
            __("Close")
          }}</Button>
        </div>
        <dl
          class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 break-words text-sm"
        >
          <dt>{{ __("From") }}</dt>
          <dd>{{ detail.data.sender }}</dd>
          <dt>{{ __("Mailbox") }}</dt>
          <dd>{{ detail.data.email_account }}</dd>
          <dt>{{ __("Original email date (UTC)") }}</dt>
          <dd>{{ formatDate(detail.data.email_date) }}</dd>
          <dt>{{ __("Status") }}</dt>
          <dd>{{ __(detail.data.status) }}</dd>
          <template v-if="detail.data.reviewed_at"
            ><dt>{{ __("Reviewed") }}</dt>
            <dd>
              {{ detail.data.reviewed_by }} ·
              {{ formatDate(detail.data.reviewed_at) }}
            </dd></template
          >
        </dl>
        <p class="mt-5 text-xs text-ink-gray-5">
          {{ __("Text preview only. Remote images and links are not loaded.") }}
        </p>
        <pre
          class="my-3 whitespace-pre-wrap break-words rounded-lg border border-outline-gray-2 p-4 font-sans text-sm"
          >{{ detail.data.preview_text }}</pre
        >
        <div v-if="detail.data.attachments?.length" class="my-4 space-y-2">
          <h3 class="text-sm font-medium">{{ __("Attachments") }}</h3>
          <a
            v-for="file in detail.data.attachments"
            :key="file.index"
            :href="attachmentUrl(detail.data.name, file.index)"
            class="block break-words text-sm underline"
            >{{ file.filename }} · {{ Math.ceil(file.size / 1024) }} KB</a
          >
        </div>
        <a
          v-if="detail.data.raw_email"
          :href="detail.data.raw_email"
          download
          class="text-sm underline"
          >{{ __("Download original email and attachments (.eml)") }}</a
        >
        <div
          v-if="
            ['Under review', 'Needs attention'].includes(detail.data.status)
          "
          class="mt-5"
        >
          <p
            class="rounded border border-outline-gray-2 bg-surface-gray-1 p-3 text-sm"
          >
            {{
              __(
                "Releasing creates a Communication for normal processing, which can use AI tokens. The original email date is retained."
              )
            }}
          </p>
          <div class="mt-4 flex gap-3">
            <Button
              variant="solid"
              :disabled="!detail.data.raw_email || decision.loading"
              @click="confirmation = 'release'"
              >{{ __("Release for processing") }}</Button
            ><Button
              :disabled="decision.loading"
              @click="confirmation = 'discard'"
              >{{ __("Discard") }}</Button
            >
          </div>
          <div
            v-if="confirmation"
            class="mt-4 rounded border border-outline-gray-3 p-4"
            role="group"
            :aria-label="__('Confirm review decision')"
          >
            <p class="text-sm">
              {{
                confirmation === "release"
                  ? __(
                      "Release this email into normal processing? Usual AI token usage will apply."
                    )
                  : __(
                      "Discard from review? The original Gmail email will be kept."
                    )
              }}
            </p>
            <div class="mt-3 flex gap-3">
              <Button
                variant="solid"
                :loading="decision.loading"
                @click="decide"
                >{{ __("Confirm") }}</Button
              ><Button
                :disabled="decision.loading"
                @click="confirmation = ''"
                >{{ __("Cancel") }}</Button
              >
            </div>
          </div>
        </div>
        <p v-if="dialogError" role="alert" class="mt-4 text-sm">
          {{ dialogError }}
        </p>
      </template>
    </dialog>
  </div>
</template>

<script setup lang="ts">
import { ref } from "vue";
import { Button, createResource } from "frappe-ui";
import { useAuthStore } from "@/stores/auth";
import { __ } from "@/translation";
const auth = useAuthStore();
const statuses = ["Under review", "Released", "Discarded", "Needs attention"];
const status = ref("Under review"),
  search = ref(""),
  mailbox = ref(""),
  start = ref(0);
const error = ref(""),
  dialogError = ref(""),
  confirmation = ref("");
const dialog = ref<HTMLDialogElement>();
const list = createResource({ url: "helpdesk.spam_review.list_emails" });
const detail = createResource({ url: "helpdesk.spam_review.email_details" });
const decision = createResource({ url: "helpdesk.spam_review.decide" });
function attachmentUrl(name: string, index: number) {
  return `/api/method/helpdesk.spam_review.download_attachment?name=${encodeURIComponent(
    name
  )}&index=${index}`;
}
function formatDate(value: string) {
  if (!value) return "—";
  const match = String(value).match(
    /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/
  );
  return match
    ? `${match[3]}/${match[2]}/${match[1]} ${match[4]}:${match[5]}`
    : value;
}
async function load() {
  if (!auth.canReviewSpam) return;
  error.value = "";
  try {
    await list.fetch({
      status: status.value,
      search: search.value,
      mailbox: mailbox.value,
      start: start.value,
    });
  } catch {
    error.value = __(
      "Could not load Spam review. Check your access and try again."
    );
  }
}
function changeStatus(value: string) {
  status.value = value;
  start.value = 0;
  load();
}
async function openEmail(name: string) {
  dialogError.value = "";
  error.value = "";
  confirmation.value = "";
  try {
    await detail.fetch({ name });
    dialog.value?.showModal();
  } catch {
    error.value = __(
      "Could not open this email. Check your access and try again."
    );
  }
}
async function decide() {
  dialogError.value = "";
  try {
    await decision.submit({
      name: detail.data.name,
      action: confirmation.value,
    });
  } catch {
    dialogError.value = __(
      "Could not save the decision. Refresh before trying again; it may already have completed."
    );
    return;
  }
  dialog.value?.close();
  await load();
  try {
    await auth.reloadUser();
  } catch {
    error.value = __("Decision saved. Refresh to update the sidebar count.");
  }
}
if (auth.canReviewSpam) load();
</script>
