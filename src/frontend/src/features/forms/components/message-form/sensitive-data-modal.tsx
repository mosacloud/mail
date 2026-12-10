import { Button, Modal, ModalSize } from "@gouvfr-lasuite/ui-components";
import { ShieldAlert } from "@gouvfr-lasuite/ui-components/icons";
import { useTranslation } from "react-i18next";
import { ReasonEnum, SensitiveDataResponse } from "@/features/api/gen";
import { Banner } from "@/features/ui/components/banner";
import { Icon } from "@/features/ui/components/icon";

type SensitiveDataModalProps = {
    result?: SensitiveDataResponse;
    onDecide: (sendAnyway: boolean) => void;
};

export const SensitiveDataModal = ({ result, onDecide }: SensitiveDataModalProps) => {
    const { t } = useTranslation();
    const hasSensitiveData = !!result?.info_types.length;
    const reasons: Record<ReasonEnum, string> = {
        [ReasonEnum.unsupported]: t("unknown file type"),
        [ReasonEnum.too_large]: t("too large to check"),
        [ReasonEnum.unreadable]: t("cannot be read, for instance protected by a password"),
        [ReasonEnum.images]: t("holds images, which are not read"),
        [ReasonEnum.partly]: t("only partly checked"),
    };

    return (
        <Modal
            isOpen={!!result}
            size={ModalSize.MEDIUM}
            onClose={() => onDecide(false)}
            titleIcon={<Icon icon={ShieldAlert} />}
            title={hasSensitiveData ? t("Sensitive data detected") : t("Message not fully checked")}
            rightActions={
                <>
                    <Button variant="secondary" color="error" onClick={() => onDecide(true)}>
                        {t("Send anyway")}
                    </Button>
                    <Button variant="primary" onClick={() => onDecide(false)}>
                        {t("Edit message")}
                    </Button>
                </>
            }
        >
            <div className="sensitive-data-modal">
                <Banner type={hasSensitiveData ? "error" : "warning"}>
                    {hasSensitiveData
                        ? t("This message contains sensitive data and is addressed to people outside your organization.")
                        : t("Parts of this message could not be checked for sensitive data, and it is addressed to people outside your organization.")}
                </Banner>
                {hasSensitiveData && (
                    <section>
                        <h3>{t("Sensitive data")}</h3>
                        <ul>
                            {result.info_types.map(({ id, name }) => <li key={id}>{name}</li>)}
                        </ul>
                    </section>
                )}
                {!!result?.unchecked.length && (
                    <section>
                        <h3>{t("Not checked")}</h3>
                        <ul>
                            {result.unchecked.map(({ name, reason }) => (
                                <li key={`${name}-${reason}`}>
                                    {name || t("The end of the message")}: {reasons[reason]}
                                </li>
                            ))}
                        </ul>
                    </section>
                )}
                <section>
                    <h3>{t("Recipients outside your organization")}</h3>
                    <ul>
                        {result?.external_recipients.map((email) => <li key={email}>{email}</li>)}
                    </ul>
                </section>
                <p>
                    {hasSensitiveData
                        ? t("Remove the sensitive data, or make sure these recipients may receive it.")
                        : t("Check these parts yourself before sending them outside your organization.")}
                </p>
            </div>
        </Modal>
    );
};
