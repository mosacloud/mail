import { Button, Modal, ModalSize } from "@gouvfr-lasuite/ui-components";
import { ShieldAlert } from "@gouvfr-lasuite/ui-components/icons";
import { useTranslation } from "react-i18next";
import { SensitiveDataResponse } from "@/features/api/gen";
import { Banner } from "@/features/ui/components/banner";
import { Icon } from "@/features/ui/components/icon";

type SensitiveDataModalProps = {
    result?: SensitiveDataResponse;
    onDecide: (sendAnyway: boolean) => void;
};

export const SensitiveDataModal = ({ result, onDecide }: SensitiveDataModalProps) => {
    const { t } = useTranslation();

    return (
        <Modal
            isOpen={!!result}
            size={ModalSize.MEDIUM}
            onClose={() => onDecide(false)}
            titleIcon={<Icon icon={ShieldAlert} />}
            title={t("Sensitive data detected")}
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
                <Banner type="error">
                    {t("This message contains sensitive data and is addressed to people outside your organization.")}
                </Banner>
                <section>
                    <h3>{t("Sensitive data")}</h3>
                    <ul>
                        {result?.info_types.map(({ id, name }) => <li key={id}>{name}</li>)}
                    </ul>
                </section>
                <section>
                    <h3>{t("Recipients outside your organization")}</h3>
                    <ul>
                        {result?.external_recipients.map((email) => <li key={email}>{email}</li>)}
                    </ul>
                </section>
                <p>{t("Remove the sensitive data, or make sure these recipients may receive it.")}</p>
            </div>
        </Modal>
    );
};
