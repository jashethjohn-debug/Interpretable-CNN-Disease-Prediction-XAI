"""Train a chest X-ray classifier using Kaggle's chest-xray-pneumonia dataset.

Expected dataset structure:
/kaggle/input/chest-xray-pneumonia/chest_xray/
  train/NORMAL, train/PNEUMONIA
  val/NORMAL,   val/PNEUMONIA
  test/NORMAL,  test/PNEUMONIA
"""

from __future__ import annotations

import argparse
from pathlib import Path

import tensorflow as tf
from tensorflow.keras import layers, models
from tensorflow.keras.callbacks import EarlyStopping, ModelCheckpoint, ReduceLROnPlateau
from tensorflow.keras.preprocessing.image import ImageDataGenerator

IMG_SIZE = (224, 224)
BATCH_SIZE = 32


def build_model(num_classes: int) -> tuple[tf.keras.Model, tf.keras.Model]:
    base = tf.keras.applications.MobileNetV2(
        include_top=False,
        weights="imagenet",
        input_shape=(IMG_SIZE[0], IMG_SIZE[1], 3),
    )
    base.trainable = False

    inputs = layers.Input(shape=(IMG_SIZE[0], IMG_SIZE[1], 3))
    x = tf.keras.applications.mobilenet_v2.preprocess_input(inputs)
    x = base(x, training=False)
    x = layers.GlobalAveragePooling2D()(x)
    x = layers.Dropout(0.35)(x)
    outputs = layers.Dense(num_classes, activation="softmax")(x)

    model = models.Model(inputs, outputs)
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=1e-3),
        loss="categorical_crossentropy",
        metrics=["accuracy"],
    )
    return model, base


def unfreeze_for_finetune(base_model: tf.keras.Model, unfreeze_layers: int) -> None:
    """Unfreeze the top N layers of MobileNetV2 (except BatchNorm layers)."""
    if unfreeze_layers <= 0:
        return

    base_model.trainable = True
    for layer in base_model.layers[:-unfreeze_layers]:
        layer.trainable = False

    for layer in base_model.layers[-unfreeze_layers:]:
        if isinstance(layer, tf.keras.layers.BatchNormalization):
            layer.trainable = False


def create_generators(dataset_root: Path):
    chest_root = dataset_root / "chest_xray"
    train_dir = chest_root / "train"
    val_dir = chest_root / "val"
    test_dir = chest_root / "test"

    if not train_dir.exists():
        raise FileNotFoundError(f"Could not find dataset folder: {train_dir}")

    train_aug = ImageDataGenerator(
        rescale=1 / 255.0,
        rotation_range=12,
        zoom_range=0.2,
        width_shift_range=0.12,
        height_shift_range=0.12,
        shear_range=0.1,
        brightness_range=(0.85, 1.15),
        horizontal_flip=True,
    )
    val_aug = ImageDataGenerator(rescale=1 / 255.0)

    train_gen = train_aug.flow_from_directory(
        train_dir,
        target_size=IMG_SIZE,
        class_mode="categorical",
        batch_size=BATCH_SIZE,
    )
    val_gen = val_aug.flow_from_directory(
        val_dir,
        target_size=IMG_SIZE,
        class_mode="categorical",
        batch_size=BATCH_SIZE,
        shuffle=False,
    )
    test_gen = val_aug.flow_from_directory(
        test_dir,
        target_size=IMG_SIZE,
        class_mode="categorical",
        batch_size=BATCH_SIZE,
        shuffle=False,
    )

    return train_gen, val_gen, test_gen


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dataset",
        default="/kaggle/input/chest-xray-pneumonia",
        help="Path to Kaggle dataset root.",
    )
    parser.add_argument(
        "--output",
        default="cnn_model/medxai_model.h5",
        help="Output model path.",
    )
    parser.add_argument(
        "--epochs",
        type=int,
        default=12,
        help="Feature-extractor training epochs (base network frozen).",
    )
    parser.add_argument(
        "--fine-tune-epochs",
        type=int,
        default=10,
        help="Additional fine-tuning epochs after unfreezing top layers.",
    )
    parser.add_argument(
        "--unfreeze-layers",
        type=int,
        default=40,
        help="Number of final MobileNetV2 layers to unfreeze for fine-tuning.",
    )
    args = parser.parse_args()

    dataset_root = Path(args.dataset)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    train_gen, val_gen, test_gen = create_generators(dataset_root)
    model, base_model = build_model(num_classes=train_gen.num_classes)

    callbacks = [
        EarlyStopping(monitor="val_loss", patience=4, restore_best_weights=True),
        ReduceLROnPlateau(monitor="val_loss", factor=0.3, patience=2, min_lr=1e-6),
        ModelCheckpoint(str(output_path), monitor="val_accuracy", save_best_only=True),
    ]

    print(f"[Phase 1/2] Training classifier head for {args.epochs} epochs...")
    model.fit(train_gen, validation_data=val_gen, epochs=args.epochs, callbacks=callbacks)

    if args.fine_tune_epochs > 0 and args.unfreeze_layers > 0:
        print(
            "[Phase 2/2] Fine-tuning with top "
            f"{args.unfreeze_layers} layers unfrozen for {args.fine_tune_epochs} epochs..."
        )
        unfreeze_for_finetune(base_model, args.unfreeze_layers)
        model.compile(
            optimizer=tf.keras.optimizers.Adam(learning_rate=1e-5),
            loss="categorical_crossentropy",
            metrics=["accuracy"],
        )

        fine_tune_callbacks = [
            EarlyStopping(monitor="val_loss", patience=3, restore_best_weights=True),
            ReduceLROnPlateau(monitor="val_loss", factor=0.5, patience=1, min_lr=1e-7),
            ModelCheckpoint(str(output_path), monitor="val_accuracy", save_best_only=True),
        ]
        model.fit(train_gen, validation_data=val_gen, epochs=args.fine_tune_epochs, callbacks=fine_tune_callbacks)

    loss, acc = model.evaluate(test_gen, verbose=1)
    print(f"Test accuracy: {acc:.4f}, loss: {loss:.4f}")

    model.save(output_path)
    print(f"Saved model to: {output_path.resolve()}")


if __name__ == "__main__":
    main()
